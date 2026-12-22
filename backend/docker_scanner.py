"""Docker scanner: container info, published ports, host-network sockets, labels."""

from __future__ import annotations

import re
import threading
import time
from dataclasses import dataclass, field, replace

from .models import PortMapping
from .netaddr import binding_ips, prefixless, safe_http_url, strip_brackets
from .port_scanner import descendant_pids, is_host_netns_mode, socket_inodes_for_pid
from .scan_status import ScanUnavailable
from . import degradations

try:
    import docker
    HAS_DOCKER = True
except ImportError:
    HAS_DOCKER = False


_TRAEFIK_HOST_FN = re.compile(r"Host(?:SNI|Regexp|Header)?\(\s*([^)]*)\)", re.IGNORECASE)
_TRAEFIK_HOST_ARG = re.compile(r"""[`'"]([^`'"]+)[`'"]""")
_UNRAID_PORT = re.compile(r"\[PORT:(\d+)\]", re.IGNORECASE)
_CADDY_DIRECTIVES = frozenset({
    "reverse_proxy", "file_server", "redir", "handle", "handle_path",
    "route", "respond", "log", "encode", "root", "php_fastcgi",
    "basicauth", "basic_auth", "header", "tls", "import", "bind",
    "rewrite", "uri", "try_files", "templates", "metrics",
})
_LOCK = threading.Lock()
_CLIENT = None
_AVAIL = False
_AVAIL_AT = 0.0
_AVAIL_TTL = 5.0
_NET_DRIVER: dict[str, str] = {}
_NET_DRIVER_MAX = 256
_LAST_PUBLISH: dict[str, list[dict]] = {}
_LAST_PUBLISH_MAX = 256
_INSPECT_CACHE: dict[str, tuple[tuple, dict, float]] = {}
_INSPECT_CACHE_MAX = 512
_INSPECT_CACHE_TTL_S = 60.0
_ACTIVE_CONTAINER_STATES = frozenset({"running", "restarting", "paused"})
_REQUIRED_SUMMARY_KEYS = ("State", "Created", "Names", "Ports")
_TRAEFIK_BAD_HOST = re.compile(r"[\\^$+*?()\[\]{}|]")


def _docker_client():
    global _CLIENT
    if not HAS_DOCKER:
        return None
    with _LOCK:
        if _CLIENT is not None:
            return _CLIENT
        try:
            _CLIENT = docker.from_env(timeout=3)
            return _CLIENT
        except Exception:
            _CLIENT = None
            return None


def _mark_available(ok: bool) -> None:
    global _AVAIL, _AVAIL_AT
    with _LOCK:
        _AVAIL = ok
        _AVAIL_AT = time.monotonic()


def clear_caches() -> None:
    with _LOCK:
        _INSPECT_CACHE.clear()


def _drop_client() -> None:
    global _CLIENT, _AVAIL, _AVAIL_AT
    with _LOCK:
        _CLIENT = None
        _AVAIL = False
        _AVAIL_AT = time.monotonic()
        _INSPECT_CACHE.clear()


def docker_available() -> bool:
    global _AVAIL, _AVAIL_AT
    if not HAS_DOCKER:
        return False
    now = time.monotonic()
    with _LOCK:
        if now - _AVAIL_AT < _AVAIL_TTL:
            return _AVAIL
    client = _docker_client()
    ok = False
    if client is not None:
        try:
            ok = bool(client.ping())
        except Exception:
            _drop_client()
            degradations.report("docker", "daemon", "unreachable")
            ok = False
    with _LOCK:
        _AVAIL, _AVAIL_AT = ok, time.monotonic()
    return ok


@dataclass
class ContainerInfo:
    name: str
    status: str
    image: str
    ports: list[PortMapping] = field(default_factory=list)
    compose_project: str | None = None
    compose_service: str | None = None
    network_mode: str | None = None
    pid: int | None = None
    urls: list[str] = field(default_factory=list)
    vhost_urls: list[str] = field(default_factory=list)
    vhost_port: int | None = None
    label_port: int | None = None
    port_labels: dict = field(default_factory=dict)
    socket_inodes: set[int] = field(default_factory=set)
    container_id: str | None = None
    pids: set[int] = field(default_factory=set)


def _sort_token(val):
    if val is None:
        return (0, 0, "")
    if isinstance(val, bool):
        return (1, int(val), "")
    if isinstance(val, int):
        return (2, val, "")
    return (3, 0, str(val))


def _tuple_sort_key(item: tuple) -> tuple:
    return tuple(_sort_token(v) for v in item)


def _summary_network_mode(row: dict) -> str:
    host_cfg = row.get("HostConfig")
    if not isinstance(host_cfg, dict):
        return ""
    return str(host_cfg.get("NetworkMode") or "").strip()


def _is_host_or_joiner_mode(mode: str) -> bool:
    low = mode.strip().lower()
    return low == "host" or low.startswith("ns:") or low.startswith("container:")


def _attrs_is_active_host_or_joiner(attrs: dict) -> bool:
    raw_state = attrs.get("State")
    status = (
        str(raw_state.get("Status") or "")
        if isinstance(raw_state, dict)
        else str(raw_state or "")
    ).strip().lower()
    if status not in _ACTIVE_CONTAINER_STATES:
        return False
    mode = str((attrs.get("HostConfig") or {}).get("NetworkMode") or "")
    return _is_host_or_joiner_mode(mode)


def _forced_reinspect_ids(summaries: list[dict]) -> set[str]:
    """IDs of active host-netns / container: joiners and any container they target."""
    forced: set[str] = set()
    by_id: dict[str, dict] = {}
    by_name: dict[str, list[str]] = {}
    all_cids: list[str] = []
    active_joiner_refs: list[str] = []

    for row in summaries:
        if not isinstance(row, dict):
            continue
        cid = row.get("Id")
        if not isinstance(cid, str) or not cid:
            continue
        by_id[cid] = row
        all_cids.append(cid)
        names = row.get("Names")
        if isinstance(names, (list, tuple)):
            for raw_name in names:
                if not isinstance(raw_name, str):
                    continue
                clean = raw_name.lstrip("/")
                if clean:
                    by_name.setdefault(clean, []).append(cid)
        state = row.get("State")
        state_low = state.strip().lower() if isinstance(state, str) else ""
        if state_low not in _ACTIVE_CONTAINER_STATES:
            continue
        mode = _summary_network_mode(row)
        if _is_host_or_joiner_mode(mode):
            forced.add(cid)
            if mode.lower().startswith("container:"):
                ref = mode.split(":", 1)[1].strip()
                if ref:
                    active_joiner_refs.append(ref)

    seen_refs: set[str] = set()
    queue = list(active_joiner_refs)
    while queue:
        ref = queue.pop(0)
        if ref in seen_refs:
            continue
        seen_refs.add(ref)
        matched: list[str] = []
        clean_ref = ref.lstrip("/")
        if clean_ref in by_name:
            matched.extend(by_name[clean_ref])
        if ref in by_id:
            matched.append(ref)
        elif len(ref) >= 12:
            for cid in all_cids:
                if cid.startswith(ref):
                    matched.append(cid)
        for target_cid in matched:
            if target_cid in forced:
                continue
            forced.add(target_cid)
            target_mode = _summary_network_mode(by_id[target_cid])
            if target_mode.lower().startswith("container:"):
                next_ref = target_mode.split(":", 1)[1].strip()
                if next_ref and next_ref not in seen_refs:
                    queue.append(next_ref)
    return forced


def _canonical_networks(networks_raw) -> tuple:
    if not isinstance(networks_raw, dict):
        return ()
    nets_list: list[tuple] = []
    for net_name, net_cfg in networks_raw.items():
        if not isinstance(net_cfg, dict):
            nets_list.append((str(net_name), "", "", "", "", ""))
            continue
        ipam = net_cfg.get("IPAMConfig")
        ipam_dict = ipam if isinstance(ipam, dict) else {}
        nets_list.append((
            str(net_name),
            str(net_cfg.get("NetworkID") or ""),
            str(net_cfg.get("IPAddress") or ""),
            str(net_cfg.get("GlobalIPv6Address") or ""),
            str(ipam_dict.get("IPv4Address") or ""),
            str(ipam_dict.get("IPv6Address") or ""),
        ))
    return tuple(sorted(nets_list, key=_tuple_sort_key))


def _summary_consistent_with_attrs(row: dict, attrs: dict) -> bool:
    if not isinstance(attrs, dict) or not attrs:
        return False
    row_id = str(row.get("Id") or "")
    if not row_id or str(attrs.get("Id") or "") != row_id:
        return False

    if "State" in row and row["State"] is not None:
        row_state = str(row.get("State") or "").strip().lower()
        attrs_state = attrs.get("State")
        if not isinstance(attrs_state, dict):
            return False
        if str(attrs_state.get("Status") or "").strip().lower() != row_state:
            return False
        if row_state == "running":
            if "Running" in attrs_state and not bool(attrs_state["Running"]):
                return False
            if bool(attrs_state.get("Paused")) or bool(attrs_state.get("Restarting")):
                return False
        elif row_state == "paused":
            if "Paused" in attrs_state and not bool(attrs_state["Paused"]):
                return False
        elif row_state == "restarting":
            if "Restarting" in attrs_state and not bool(attrs_state["Restarting"]):
                return False
        elif row_state in ("created", "exited", "dead"):
            if bool(attrs_state.get("Running")):
                return False

    attrs_name = attrs.get("Name")
    row_names = row.get("Names")
    if attrs_name and isinstance(row_names, (list, tuple)) and row_names:
        clean_names = {str(n).lstrip("/") for n in row_names if isinstance(n, str)}
        if str(attrs_name).lstrip("/") not in clean_names:
            return False

    row_host_cfg = row.get("HostConfig")
    if isinstance(row_host_cfg, dict) and "NetworkMode" in row_host_cfg:
        attrs_host_cfg = attrs.get("HostConfig")
        attrs_mode = attrs_host_cfg.get("NetworkMode") if isinstance(attrs_host_cfg, dict) else ""
        if str(attrs_mode or "") != str(row_host_cfg.get("NetworkMode") or ""):
            return False

    row_net_settings = row.get("NetworkSettings")
    row_networks = row_net_settings.get("Networks") if isinstance(row_net_settings, dict) else None
    attrs_net_settings = attrs.get("NetworkSettings")
    if attrs_net_settings is not None and not isinstance(attrs_net_settings, dict):
        return False
    if isinstance(row_networks, dict):
        attrs_networks = (attrs_net_settings or {}).get("Networks")
        if attrs_networks is not None and not isinstance(attrs_networks, dict):
            return False
        if _canonical_networks(row_networks) != _canonical_networks(attrs_networks or {}):
            return False

    if "Ports" in row and row["Ports"] is not None:
        summary_ports: set[tuple[int, int, str, str]] = set()
        for p in row.get("Ports") or ():
            if not isinstance(p, dict):
                return False
            pub = p.get("PublicPort")
            if pub is None:
                continue
            priv = p.get("PrivatePort")
            try:
                pub_i = int(pub)
                priv_i = int(priv)
            except (TypeError, ValueError):
                return False
            if pub_i < 1 or pub_i > 65535 or priv_i < 1 or priv_i > 65535:
                continue
            proto = str(p.get("Type") or "tcp").strip().lower() or "tcp"
            ip = strip_brackets(str(p.get("IP") or "0.0.0.0").strip()) or "0.0.0.0"
            summary_ports.add((pub_i, priv_i, proto, ip))

        raw_net_ports = (attrs_net_settings or {}).get("Ports")
        if raw_net_ports is not None and not isinstance(raw_net_ports, dict):
            return False
        attrs_ports: set[tuple[int, int, str, str]] = set()
        for spec, binding_list in (raw_net_ports or {}).items():
            if binding_list is None:
                continue
            if isinstance(binding_list, dict):
                binding_list = [binding_list]
            if not isinstance(binding_list, list):
                return False
            cp, proto = _split_port_spec(spec)
            if cp is None:
                continue
            proto = str(proto or "tcp").strip().lower() or "tcp"
            for b in binding_list:
                if not isinstance(b, dict):
                    continue
                hp = _usable_host_port(b.get("HostPort"))
                if hp is None:
                    continue
                ip = strip_brackets(str(b.get("HostIp") or "0.0.0.0").strip()) or "0.0.0.0"
                attrs_ports.add((hp, cp, proto, ip))

        if summary_ports != attrs_ports:
            return False

    return True


def _summary_matches_attrs(row: dict, attrs: dict) -> bool:
    if "State" not in row or row["State"] is None:
        return False
    return _summary_consistent_with_attrs(row, attrs)


def _summary_fingerprint(row: dict) -> tuple | None:
    if not isinstance(row, dict):
        return None
    cid = row.get("Id")
    if not isinstance(cid, str) or not cid:
        return None
    for key in _REQUIRED_SUMMARY_KEYS:
        if key not in row or row[key] is None:
            return None
    state = row["State"]
    if not isinstance(state, str):
        return None
    created = row["Created"]
    raw_names = row["Names"]
    raw_ports = row["Ports"]
    if not isinstance(raw_names, (list, tuple)) or not isinstance(raw_ports, (list, tuple)):
        return None
    names = tuple(raw_names)
    ports_list: list[tuple] = []
    for p in raw_ports:
        if not isinstance(p, dict):
            return None
        ports_list.append((
            p.get("IP"),
            p.get("PrivatePort"),
            p.get("PublicPort"),
            p.get("Type"),
        ))
    ports_tuple = tuple(sorted(ports_list, key=_tuple_sort_key))

    host_cfg = row.get("HostConfig")
    network_mode = host_cfg.get("NetworkMode") if isinstance(host_cfg, dict) else None

    net_settings = row.get("NetworkSettings")
    networks_raw = net_settings.get("Networks") if isinstance(net_settings, dict) else None
    nets_tuple = _canonical_networks(networks_raw)

    labels_raw = row.get("Labels")
    if isinstance(labels_raw, dict):
        labels_tuple = tuple(sorted(labels_raw.items(), key=_tuple_sort_key))
    else:
        labels_tuple = ()

    fp = (
        cid,
        state,
        created,
        names,
        ports_tuple,
        network_mode,
        nets_tuple,
        labels_tuple,
    )
    try:
        hash(fp)
    except TypeError:
        return None
    return fp


def _is_not_found_error(exc: Exception) -> bool:
    if HAS_DOCKER and isinstance(exc, docker.errors.NotFound):
        return True
    if getattr(exc, "status_code", None) == 404:
        return True
    resp = getattr(exc, "response", None)
    return getattr(resp, "status_code", None) == 404


def _lookup_inspect(cid: str, fp: tuple) -> dict | None:
    now = time.monotonic()
    with _LOCK:
        entry = _INSPECT_CACHE.get(cid)
        if entry is None:
            return None
        cached_fp, attrs, cached_at = entry
        if cached_fp != fp or (now - cached_at) >= _INSPECT_CACHE_TTL_S:
            _INSPECT_CACHE.pop(cid, None)
            return None
        _INSPECT_CACHE[cid] = _INSPECT_CACHE.pop(cid)
        return attrs


def _cache_inspect(cid: str, fp: tuple, attrs: dict) -> None:
    now = time.monotonic()
    with _LOCK:
        _lru_put(_INSPECT_CACHE, cid, (fp, attrs, now), _INSPECT_CACHE_MAX)


def _evict_inspect(cid: str) -> None:
    with _LOCK:
        _INSPECT_CACHE.pop(cid, None)


def _scan_containers_low_level(
    list_fn,
    inspect_fn,
) -> list[tuple[dict, str, str, dict, str | None]]:
    for attempt in range(2):
        try:
            summaries = list_fn(all=True)
        except Exception:
            _drop_client()
            degradations.report("docker", "daemon", "list failed")
            raise ScanUnavailable("Docker list failed")

        if not isinstance(summaries, list):
            _drop_client()
            degradations.report("docker", "daemon", "invalid container list")
            raise ScanUnavailable("Invalid Docker container list")
        for row in summaries:
            if (
                not isinstance(row, dict)
                or not isinstance(row.get("Id"), str)
                or not row["Id"].strip()
            ):
                _drop_client()
                degradations.report("docker", "daemon", "invalid container entry")
                raise ScanUnavailable("Invalid Docker container entry")

        forced_ids = _forced_reinspect_ids(summaries)
        seen_cids: set[str] = set()
        inspected: list[tuple[dict, str, str, dict, str | None]] = []
        inconsistent = False

        for row in summaries:
            cid = row["Id"]
            seen_cids.add(cid)
            fp = None if cid in forced_ids else _summary_fingerprint(row)
            attrs = _lookup_inspect(cid, fp) if fp is not None else None
            if attrs is None:
                try:
                    attrs = inspect_fn(cid) or {}
                except Exception as exc:
                    if _is_not_found_error(exc):
                        _evict_inspect(cid)
                        seen_cids.discard(cid)
                        continue
                    _drop_client()
                    degradations.report("docker", "daemon", "list failed")
                    raise ScanUnavailable("Docker list failed")
                if not _summary_consistent_with_attrs(row, attrs):
                    _evict_inspect(cid)
                    inconsistent = True
                    break
                if (
                    fp is not None
                    and not _attrs_is_active_host_or_joiner(attrs)
                    and _summary_matches_attrs(row, attrs)
                ):
                    _cache_inspect(cid, fp, attrs)
                else:
                    _evict_inspect(cid)

            raw_name = attrs.get("Name")
            if raw_name is not None:
                name = str(raw_name).lstrip("/")
            else:
                raw_names = row.get("Names") or ()
                name = str(raw_names[0]).lstrip("/") if raw_names else ""
            raw_state = attrs.get("State")
            if isinstance(raw_state, dict):
                status = str(raw_state.get("Status") or row.get("State") or "")
            elif raw_state is not None:
                status = str(raw_state)
            else:
                status = str(row.get("State") or "")
            labels = (attrs.get("Config") or {}).get("Labels") or {}
            eff_cid = (attrs.get("Id") or cid or "") or None
            inspected.append((attrs, name, status, labels, eff_cid))

        if inconsistent:
            if attempt == 0:
                continue
            _drop_client()
            degradations.report("docker", "daemon", "inconsistent container state")
            raise ScanUnavailable("Docker container state inconsistent")

        with _LOCK:
            stale = [k for k in _INSPECT_CACHE if k not in seen_cids]
            for k in stale:
                del _INSPECT_CACHE[k]
        return inspected

    raise ScanUnavailable("Docker container state inconsistent")


def _scan_containers_collection(client) -> list[tuple[dict, str, str, dict, str | None]]:
    try:
        containers = client.containers.list(all=True, ignore_removed=True)
    except Exception:
        _drop_client()
        degradations.report("docker", "daemon", "list failed")
        raise ScanUnavailable("Docker list failed")
    out: list[tuple[dict, str, str, dict, str | None]] = []
    for c in containers:
        attrs = c.attrs or {}
        labels = c.labels or {}
        cid = getattr(c, "id", None) or (attrs.get("Id") or "") or None
        out.append((attrs, c.name, c.status, labels, cid))
    return out


def _build_container_info(
    client,
    attrs: dict,
    *,
    name: str,
    status: str,
    labels: dict,
    cid: str | None,
) -> tuple[ContainerInfo, dict]:
    host_config = attrs.get("HostConfig") or {}
    network_mode = host_config.get("NetworkMode") or ""
    raw_state = attrs.get("State")
    state = raw_state if isinstance(raw_state, dict) else {}
    pid = int(state.get("Pid") or 0) or None
    config = attrs.get("Config") or {}
    env = config.get("Env")
    vurls, vport = extract_nginx_vhosts(labels, env)
    ports = extract_ports(attrs)
    ports.extend(_macvlan_ports(client, attrs, ports))
    info = ContainerInfo(
        name=name,
        status=status,
        image=config.get("Image", "unknown"),
        ports=ports,
        compose_project=labels.get("com.docker.compose.project"),
        compose_service=labels.get("com.docker.compose.service"),
        network_mode=network_mode or None,
        pid=pid,
        urls=extract_label_urls(labels, env, include_nginx=False, ports=ports),
        vhost_urls=vurls,
        vhost_port=vport,
        label_port=_traefik_service_port(labels),
        port_labels=extract_port_labels(labels),
        container_id=cid,
    )
    exposed = config.get("ExposedPorts") or {}
    return info, exposed


def scan_containers() -> list[ContainerInfo]:
    client = _docker_client()
    if client is None:
        _mark_available(False)
        raise ScanUnavailable("Docker unavailable")

    api = getattr(client, "api", None)
    list_fn = getattr(api, "containers", None)
    inspect_fn = getattr(api, "inspect_container", None)
    if callable(list_fn) and callable(inspect_fn):
        inspected = _scan_containers_low_level(list_fn, inspect_fn)
    else:
        inspected = _scan_containers_collection(client)
    _mark_available(True)

    result: list[ContainerInfo] = []
    exposed_by_id: dict[str, dict] = {}
    for attrs, name, status, labels, cid in inspected:
        info, exposed = _build_container_info(
            client, attrs, name=name, status=status, labels=labels, cid=cid,
        )
        result.append(info)
        if cid:
            exposed_by_id[cid] = exposed
    _attach_host_netns_sockets(result, exposed_by_id)
    return result


def _network_is_host_netns(
    mode: str | None,
    by_name: dict[str, ContainerInfo],
    by_id: dict[str, ContainerInfo],
    seen: set[str] | None = None,
) -> bool:
    """True for ``host`` and for ``container:`` joiners of a host-netns target."""
    mode = mode or ""
    if mode == "host" or is_host_netns_mode(mode):
        return True
    if not mode.startswith("container:"):
        return False
    ref = mode.split(":", 1)[1].strip()
    if not ref:
        return False
    seen = seen if seen is not None else set()
    if ref in seen:
        return False
    seen.add(ref)
    target = _resolve_container_ref(ref, by_name, by_id)
    if target is None:
        return False
    return _network_is_host_netns(target.network_mode, by_name, by_id, seen)


def _resolve_container_ref(
    ref: str,
    by_name: dict[str, ContainerInfo],
    by_id: dict[str, ContainerInfo],
) -> ContainerInfo | None:
    if ref in by_name:
        return by_name[ref]
    if ref in by_id:
        return by_id[ref]
    if len(ref) < 12:
        return None
    matches: list[ContainerInfo] = []
    seen: set[str] = set()
    for key, info in by_id.items():
        if not key.startswith(ref):
            continue
        cid = info.container_id or key
        if cid in seen:
            continue
        seen.add(cid)
        matches.append(info)
    if len(matches) == 1:
        return matches[0]
    return None


def _attach_host_netns_sockets(
    containers: list[ContainerInfo],
    exposed_by_id: dict[str, dict] | None = None,
) -> None:
    by_name = {c.name: c for c in containers if c.name}
    by_id: dict[str, ContainerInfo] = {}
    for c in containers:
        if not c.container_id:
            continue
        by_id[c.container_id] = c
        by_id[c.container_id[:12]] = c
    exposed_by_id = exposed_by_id or {}
    for c in containers:
        if not _network_is_host_netns(c.network_mode, by_name, by_id):
            continue
        if (c.network_mode or "").startswith("container:"):
            _add_expose_ports(c.ports, exposed_by_id.get(c.container_id) or {})
        if not c.pid:
            continue
        tree_pids = set(descendant_pids(c.pid))
        tree_pids.add(c.pid)
        c.pids = tree_pids
        inodes: set[int] = set()
        for child_pid in tree_pids:
            inodes |= socket_inodes_for_pid(child_pid)
        c.socket_inodes = inodes


def _add_expose_ports(ports: list[PortMapping], exposed: dict) -> None:
    seen = {
        (p.host_port, p.host_ip, p.container_port, p.protocol)
        for p in ports
    }
    for spec in exposed or {}:
        cp, protocol = _split_port_spec(spec)
        if cp is None:
            continue
        protocol = str(protocol or "tcp").lower()
        key = (cp, "0.0.0.0", cp, protocol)
        if key in seen:
            continue
        seen.add(key)
        ports.append(PortMapping(
            host_port=cp,
            host_ip="0.0.0.0",
            container_port=cp,
            protocol=protocol,
            source="expose",
        ))


def extract_ports(attrs: dict) -> list[PortMapping]:
    """Host→container mappings from PortBindings, NetworkSettings, and host-network ExposedPorts."""
    ports: list[PortMapping] = []
    seen: set[tuple] = set()

    def _add(host_port, host_ip, container_port, protocol, source="publish"):
        try:
            hp = int(host_port)
            cp = int(container_port) if container_port is not None else None
        except (TypeError, ValueError):
            return
        if hp < 1 or hp > 65535:
            return
        host_ip = host_ip or "0.0.0.0"
        if isinstance(host_ip, str):
            host_ip = strip_brackets(host_ip)
        protocol = str(protocol or "tcp").lower()
        key = (hp, host_ip, cp, protocol)
        if key in seen:
            if source != "expose":
                for i, row in enumerate(ports):
                    if (row.host_port, row.host_ip, row.container_port, row.protocol) == key:
                        ports[i] = replace(row, source=source)
            return
        seen.add(key)
        ports.append(PortMapping(
            host_port=hp,
            host_ip=host_ip,
            container_port=cp,
            protocol=protocol,
            source=source,
        ))

    def _add_bindings(spec_map):
        for spec, binding_list in (spec_map or {}).items():
            if isinstance(binding_list, dict):
                binding_list = [binding_list]
            if not isinstance(binding_list, list):
                continue
            cp, protocol = _split_port_spec(spec)
            assigned: list[tuple[int, str]] = []
            pending_ips: list[str] = []
            for b in binding_list:
                if not isinstance(b, dict):
                    continue
                hp = _usable_host_port(b.get("HostPort"))
                hips = binding_ips(b.get("HostIp"))
                if hp is None:
                    pending_ips.extend(hips)
                    continue
                for hip in hips:
                    assigned.append((hp, hip))
                    _add(hp, hip, cp, protocol)
            if assigned and pending_ips:
                hp = assigned[0][0]
                for hip in pending_ips:
                    _add(hp, hip, cp, protocol)

    _add_bindings((attrs.get("HostConfig") or {}).get("PortBindings") or {})
    _add_bindings((attrs.get("NetworkSettings") or {}).get("Ports") or {})

    network_mode = (attrs.get("HostConfig") or {}).get("NetworkMode") or ""
    if network_mode == "host" or is_host_netns_mode(network_mode):
        exposed = (attrs.get("Config") or {}).get("ExposedPorts") or {}
        for spec in exposed:
            cp, protocol = _split_port_spec(spec)
            if cp is not None:
                _add(cp, "0.0.0.0", cp, protocol, "expose")

    cid = str(attrs.get("Id") or "")
    status = str((attrs.get("State") or {}).get("Status") or "").lower()
    published = [p for p in ports if p.source != "expose"]
    expose = [p for p in ports if p.source == "expose"]
    stopped = status not in ("running", "paused", "restarting")
    if cid and stopped:
        recalled = _recall_publish(cid)
        if recalled:
            published = _merge_recalled(published, recalled)
    if published and cid:
        _remember_publish(cid, published)
        return published + expose
    return ports


def _merge_recalled(current: list[PortMapping], recalled: list[PortMapping]) -> list[PortMapping]:
    keys = {
        (p.host_port, p.host_ip, p.container_port, p.protocol)
        for p in current
    }
    out = list(current)
    for p in recalled:
        key = (p.host_port, p.host_ip, p.container_port, p.protocol)
        if key in keys:
            continue
        keys.add(key)
        out.append(p)
    return out


def _lru_put(store: dict, key: str, value, max_size: int) -> None:
    if key in store:
        del store[key]
    elif max_size > 0 and len(store) >= max_size:
        oldest = next(iter(store), None)
        if oldest is not None:
            del store[oldest]
    store[key] = value


def _remember_publish(cid: str, ports: list[PortMapping]) -> None:
    with _LOCK:
        _lru_put(_LAST_PUBLISH, cid, list(ports), _LAST_PUBLISH_MAX)


def _recall_publish(cid: str) -> list[PortMapping]:
    with _LOCK:
        rows = _LAST_PUBLISH.get(cid)
        if rows is not None:
            _LAST_PUBLISH[cid] = _LAST_PUBLISH.pop(cid)
    return list(rows) if rows else []


def _network_driver(client, net_id: str) -> str:
    if not net_id:
        return ""
    with _LOCK:
        cached = _NET_DRIVER.get(net_id)
    if cached is not None:
        return cached
    driver = ""
    try:
        net = client.networks.get(net_id)
        driver = str((net.attrs or {}).get("Driver") or "")
    except Exception:
        driver = ""
    with _LOCK:
        _lru_put(_NET_DRIVER, net_id, driver, _NET_DRIVER_MAX)
    return driver


def _macvlan_ports(client, attrs: dict, existing: list[PortMapping]) -> list[PortMapping]:
    """macvlan/ipvlan IPs are reachable on the LAN without Docker PortBindings."""
    extra: list[PortMapping] = []
    networks = (attrs.get("NetworkSettings") or {}).get("Networks") or {}
    exposed = (attrs.get("Config") or {}).get("ExposedPorts") or {}
    if not isinstance(networks, dict) or not exposed:
        return extra
    seen = {(p.host_port, p.host_ip, p.protocol) for p in existing}
    for name, net in networks.items():
        if not isinstance(net, dict):
            continue
        nid = net.get("NetworkID") or name
        if _network_driver(client, nid) not in ("macvlan", "ipvlan"):
            continue
        ips = _macvlan_ips(net)
        if not ips:
            continue
        for ip in ips:
            for spec in exposed:
                cp, protocol = _split_port_spec(spec)
                if cp is None:
                    continue
                protocol = str(protocol or "tcp").lower()
                row_key = (cp, ip, protocol)
                if row_key in seen:
                    continue
                seen.add(row_key)
                extra.append(PortMapping(
                    host_port=cp,
                    host_ip=ip,
                    container_port=cp,
                    protocol=protocol,
                    source="macvlan",
                ))
    return extra


def _usable_host_port(raw) -> int | None:
    if raw is None or raw is False:
        return None
    text = str(raw).strip()
    if not text:
        return None
    try:
        hp = int(text)
    except (TypeError, ValueError):
        return None
    if hp < 1 or hp > 65535:
        return None
    return hp


def _macvlan_ips(net: dict) -> list[str]:
    ips: list[str] = []
    for key in ("IPAddress", "GlobalIPv6Address", "IPv6Address"):
        ip = prefixless(net.get(key))
        if ip and ip not in ips:
            ips.append(ip)
    ipam = net.get("IPAMConfig")
    if isinstance(ipam, dict):
        for key in ("IPv4Address", "IPv6Address"):
            ip = prefixless(ipam.get(key))
            if ip and ip not in ips:
                ips.append(ip)
    for key in ("SecondaryIPAddresses", "SecondaryIPv6Addresses"):
        extra = net.get(key) or []
        if not isinstance(extra, list):
            continue
        for item in extra:
            if isinstance(item, str):
                ip = prefixless(item)
            elif isinstance(item, dict):
                ip = prefixless(
                    item.get("Addr") or item.get("IPAddress") or item.get("IPv6Address"),
                )
            else:
                continue
            if ip and ip not in ips:
                ips.append(ip)
    return ips


_PORT_LIGHT_LABEL = re.compile(r"^port-light\.port\.(\d+)\.(name|category)$")


def extract_port_labels(labels: dict | None) -> dict:
    """``port-light.port.<container-port>.name|category`` labels, keyed by port.

    Values are trimmed and capped at 80 chars; anything malformed is ignored.
    """
    out: dict = {}
    for key, val in (labels or {}).items():
        m = _PORT_LIGHT_LABEL.match(str(key or ""))
        if not m:
            continue
        try:
            cp = int(m.group(1))
        except ValueError:
            continue
        if not 1 <= cp <= 65535:
            continue
        text = str(val or "").strip()[:80]
        if not text:
            continue
        out.setdefault(cp, {})[m.group(2)] = text
    return out


def _traefik_service_port(labels: dict | None) -> int | None:
    """Container port for Traefik/homepage URLs: the Host() router's service, if unique."""
    service_ports: dict[str, int] = {}
    router_service: dict[str, str] = {}
    host_routers: set[str] = set()
    for key, val in (labels or {}).items():
        lk = str(key).lower()
        if lk.endswith(".loadbalancer.server.port"):
            parts = lk.split(".")
            try:
                name = parts[parts.index("services") + 1]
            except (ValueError, IndexError):
                continue
            try:
                port = int(str(val).strip())
            except (TypeError, ValueError):
                continue
            if 1 <= port <= 65535:
                service_ports[name] = port
            continue
        if "routers" not in lk:
            continue
        router = _traefik_router_name(lk)
        if not router:
            continue
        if lk.endswith(".service") and isinstance(val, str) and val.strip():
            router_service[router] = val.strip().lower()
        elif lk.endswith(".rule"):
            low = str(val).lower()
            if "host(" in low or "hostsni(" in low or "hostheader(" in low:
                host_routers.add(router)
    picked: list[int] = []
    for router in host_routers:
        svc = router_service.get(router) or router
        port = service_ports.get(svc)
        if port and port not in picked:
            picked.append(port)
    if len(picked) == 1:
        return picked[0]
    if len(picked) > 1:
        return None
    uniq = list(dict.fromkeys(service_ports.values()))
    if len(uniq) == 1:
        return uniq[0]
    return None


def _traefik_router_name(label_key: str) -> str:
    parts = str(label_key).lower().split(".")
    try:
        idx = parts.index("routers")
        return parts[idx + 1]
    except (ValueError, IndexError):
        return ""


def _traefik_router_https(labels: dict, router: str) -> bool:
    if not router:
        return True
    prefix = f"traefik.http.routers.{router}.".lower()
    entrypoints = ""
    tls = False
    for key, val in labels.items():
        lk = str(key).lower()
        if not lk.startswith(prefix):
            continue
        field = lk[len(prefix):]
        if field == "tls" or field.startswith("tls."):
            if not _label_is_off(val):
                tls = True
        elif field == "entrypoints":
            entrypoints = str(val).lower()
    if tls:
        return True
    if "websecure" in entrypoints or "https" in entrypoints:
        return True
    if entrypoints and "web" in entrypoints.split(",") and "websecure" not in entrypoints:
        return False
    if entrypoints.strip() in ("web", "http"):
        return False
    return True


def _ok_traefik_host(host: str) -> bool:
    if not host or "*" in host:
        return False
    if _TRAEFIK_BAD_HOST.search(host):
        return False
    if "/" in host or " " in host:
        return False
    return True


def extract_label_urls(
    labels: dict,
    env: list | None = None,
    *,
    include_nginx: bool = True,
    ports: list[PortMapping] | None = None,
) -> list[str]:
    """Traefik Host() / HostSNI() / HostHeader(), Caddy sites, nginx-proxy VIRTUAL_HOST."""
    urls: list[str] = []
    seen: set[str] = set()
    labels = labels or {}
    env_map = _env_map(env)
    traefik_off = any(
        str(key).lower() == "traefik.enable" and _label_is_off(val)
        for key, val in labels.items()
    )

    def _add(url: str):
        cleaned = safe_http_url(url)
        if cleaned and cleaned not in seen:
            seen.add(cleaned)
            urls.append(cleaned)

    for key, val in labels.items():
        if not val or not isinstance(val, str):
            continue
        lk = key.lower()
        if "traefik" in lk and lk.endswith(".rule"):
            if traefik_off:
                continue
            router = _traefik_router_name(lk)
            scheme = "https" if _traefik_router_https(labels, router) else "http"
            regexp = "hostregexp" in val.lower()
            for args in _TRAEFIK_HOST_FN.findall(val):
                for host in _TRAEFIK_HOST_ARG.findall(args):
                    if not _ok_traefik_host(host):
                        continue
                    if regexp and _TRAEFIK_BAD_HOST.search(host):
                        continue
                    _add(f"{scheme}://{host}")
        elif lk == "caddy" or (lk.startswith("caddy_") and lk[6:].isdigit()):
            raw = val.strip()
            if raw.lower().startswith(("http://", "https://")):
                first = raw.split()[0].rstrip("/")
                if "*" not in first:
                    _add(first)
            else:
                host = raw.split()[0].strip()
                if _looks_like_hostname(host):
                    _add(host)
        elif lk in ("homepage.href", "wud.href"):
            if "{" in val or "}" in val:
                continue
            _add(val)
        elif lk == "net.unraid.docker.webui":
            _add(expand_unraid_webui(val, ports))

    if include_nginx:
        for url in _nginx_vhost_urls(labels, env_map):
            _add(url)

    return urls


def extract_nginx_vhosts(
    labels: dict | None,
    env: list | None = None,
) -> tuple[list[str], int | None]:
    """nginx-proxy VIRTUAL_HOST / LETSENCRYPT_HOST plus optional VIRTUAL_PORT."""
    env_map = _env_map(env)
    labels = labels or {}
    urls: list[str] = []
    seen: set[str] = set()
    for raw in _nginx_vhost_urls(labels, env_map):
        cleaned = safe_http_url(raw)
        if cleaned and cleaned not in seen:
            seen.add(cleaned)
            urls.append(cleaned)
    return urls, _nginx_virtual_port(labels, env_map, bool(urls))


def _nginx_vhost_urls(labels: dict, env_map: dict[str, str]) -> list[str]:
    out: list[str] = []
    for key, val in labels.items():
        if not val or not isinstance(val, str):
            continue
        if str(key).lower() not in ("virtual_host", "letsencrypt_host"):
            continue
        for host in val.split(","):
            host = host.strip()
            if host and "*" not in host:
                out.append(host)
    for key in ("VIRTUAL_HOST", "LETSENCRYPT_HOST"):
        val = env_map.get(key)
        if not val:
            continue
        for host in val.split(","):
            host = host.strip()
            if host and "*" not in host:
                out.append(host)
    return out


def _nginx_virtual_port(labels: dict, env_map: dict[str, str], has_vhost: bool) -> int | None:
    candidates = (
        env_map.get("VIRTUAL_PORT"),
        labels.get("VIRTUAL_PORT"),
        labels.get("virtual_port"),
    )
    for raw in candidates:
        if raw is None or raw is False:
            continue
        try:
            port = int(str(raw).strip())
        except (TypeError, ValueError):
            continue
        if 1 <= port <= 65535:
            return port
    return 80 if has_vhost else None


def _env_map(env: list | None) -> dict[str, str]:
    out: dict[str, str] = {}
    for item in env or []:
        if not isinstance(item, str) or "=" not in item:
            continue
        key, _, val = item.partition("=")
        if key:
            out[key] = val
    return out


def _looks_like_hostname(host: str) -> bool:
    text = (host or "").strip()
    if not text or text.startswith("{") or "/" in text:
        return False
    if "*" in text:
        return False
    if text.startswith("["):
        return True
    head = text.split(":", 1)[0].lower()
    if not head or head in _CADDY_DIRECTIVES:
        return False
    if head in ("localhost", "127.0.0.1", "::1"):
        return True
    return "." in head


def _label_is_off(val) -> bool:
    if val is False:
        return True
    return str(val).strip().lower() in ("false", "0", "no", "off")


def expand_unraid_webui(val: str, ports: list[PortMapping] | None = None) -> str:
    """Turn Unraid ``http://[IP]:[PORT:8096]/`` templates into a real URL."""
    text = (val or "").strip()
    missing = False

    def _host_port(match: re.Match) -> str:
        nonlocal missing
        n = int(match.group(1))
        for row in ports or []:
            cp = row.container_port
            hp = row.host_port
            if cp is None:
                continue
            try:
                if int(cp) == n and 1 <= int(hp) <= 65535:
                    return str(hp)
            except (TypeError, ValueError):
                continue
        if ports is None:
            return str(n)
        missing = True
        return ""

    text = _UNRAID_PORT.sub(_host_port, text)
    if missing:
        return ""
    text = text.replace("[IP]", "localhost").replace("[HOSTNAME]", "localhost")
    if re.search(r"\[PORT\]", text, re.IGNORECASE):
        return ""
    return text


def _split_port_spec(spec: str) -> tuple[int | None, str]:
    spec = str(spec)
    if "/" in spec:
        cp, protocol = spec.split("/", 1)
    else:
        cp, protocol = spec, "tcp"
    try:
        return int(cp), protocol
    except ValueError:
        return None, protocol
