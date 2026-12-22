from __future__ import annotations

import os

import pytest

from backend.classification import classify
from backend.compose_scanner import (
    ComposeWouldFail,
    _find_compose_files,
    _read_env_file,
    expand_port_range,
    parse_expose_entry,
    parse_port_entry,
    parse_short_port,
    scan_compose_files,
    scan_compose_tree,
    substitute_vars,
)
from backend.models import PortMapping
from backend.docker_scanner import (
    ContainerInfo,
    _attach_host_netns_sockets,
    _macvlan_ports,
    _network_is_host_netns,
    _recall_publish,
    _remember_publish,
    _resolve_container_ref,
    _traefik_service_port,
    extract_label_urls,
    extract_nginx_vhosts,
    extract_ports,
)
from backend.netaddr import safe_http_url
from backend.port_scanner import (
    ListeningPort,
    _fill_process_names,
    descendant_pids,
    host_proc_available,
    is_host_netns_mode,
    listen_scan_source,
    normalize_ip,
    parse_lsof_line,
    parse_proc_net_line,
    parse_ss_line,
)


def test_parse_short_port_basic():
    assert parse_short_port("8080:80") == [
        {"host_port": 8080, "container_port": 80, "protocol": "tcp", "host_ip": None}
    ]
    bound = parse_short_port("0.0.0.0:443:8443/tcp")[0]
    assert bound["host_port"] == 443
    assert bound["host_ip"] == "0.0.0.0"
    assert parse_short_port("53:53/udp")[0]["protocol"] == "udp"
    mapped = parse_short_port("53/udp:53")[0]
    assert mapped["host_port"] == 53
    assert mapped["protocol"] == "udp"
    assert parse_short_port("8080") == []


def test_port_range_expansion():
    assert expand_port_range("3000-3002") == [3000, 3001, 3002]
    assert len(expand_port_range("1000-1127")) == 128
    with pytest.raises(ComposeWouldFail, match="expansion limit"):
        expand_port_range("1000-5096")
    hosts = parse_short_port("6000-6002:80")
    assert [p["host_port"] for p in hosts] == [6000, 6001, 6002]
    long = parse_port_entry({"published": "9000-9001", "target": 80, "protocol": "tcp"})
    assert [p["host_port"] for p in long] == [9000, 9001]


def test_compose_include_and_depth(tmp_path):
    nested = tmp_path / "apps" / "wiki"
    nested.mkdir(parents=True)
    included = tmp_path / "shared" / "ports.yml"
    included.parent.mkdir()
    included.write_text(
        "services:\n  db:\n    ports:\n      - '5432:5432'\n",
        encoding="utf-8",
    )
    (nested / "compose.yml").write_text(
        "include:\n  - ../../shared/ports.yml\n"
        "services:\n  wiki:\n    ports:\n      - '3000-3001:80'\n",
        encoding="utf-8",
    )
    ports = scan_compose_files(str(tmp_path))
    numbers = sorted({p.port for p in ports})
    assert 5432 in numbers
    assert 3000 in numbers
    assert 3001 in numbers
    db = [p for p in ports if p.port == 5432]
    assert {p.project_dir for p in db} == {"apps/wiki"}
    assert {p.project_name for p in db} == {"wiki"}


def test_compose_depth_does_not_enter_children_beyond_the_limit(tmp_path, monkeypatch):
    """Depth 1 includes project files without touching project data dirs."""
    project = tmp_path / "app"
    private_data = project / "private-data"
    private_data.mkdir(parents=True)
    compose = project / "compose.yml"
    compose.write_text("services: {}\n", encoding="utf-8")

    real_scandir = os.scandir

    def guarded_scandir(path):
        if os.path.abspath(os.fspath(path)) == os.path.abspath(str(private_data)):
            raise PermissionError(str(private_data))
        return real_scandir(path)

    monkeypatch.setattr(os, "scandir", guarded_scandir)
    files, truncated = _find_compose_files(str(tmp_path), max_depth=1, max_files=10)

    assert files == [str(compose)]
    assert truncated is False


def test_compose_discovery_can_exclude_directory_names(tmp_path):
    app = tmp_path / "app"
    data = app / "data"
    data.mkdir(parents=True)
    main = app / "compose.yml"
    ignored = data / "compose.yml"
    main.write_text("include:\n  - data/compose.yml\n", encoding="utf-8")
    ignored.write_text(
        "services:\n  nested:\n    ports:\n      - '9123:80'\n",
        encoding="utf-8",
    )

    files, truncated = _find_compose_files(
        str(tmp_path), max_depth=4, max_files=10, exclude_dirs=("data",),
    )

    assert files == [str(main)]
    assert truncated is False
    assert {row.port for row in scan_compose_files(
        str(tmp_path), max_depth=4, max_files=10, exclude_dirs=("data",),
    )} == {9123}


def test_include_env_file_and_export(tmp_path):
    shared = tmp_path / "shared"
    app = tmp_path / "apps" / "web"
    shared.mkdir()
    app.mkdir(parents=True)
    (shared / "stack.env").write_text("export WEB_PORT=9080\n", encoding="utf-8")
    (shared / "ports.yml").write_text(
        "services:\n  web:\n    ports:\n      - '${WEB_PORT}:80'\n",
        encoding="utf-8",
    )
    (app / "compose.yml").write_text(
        "include:\n  - path: ../../shared/ports.yml\n    env_file: ../../shared/stack.env\n",
        encoding="utf-8",
    )
    (app / ".env").write_text("export LOCAL_PORT=18080\n", encoding="utf-8")
    (app / "compose.yml").write_text(
        (app / "compose.yml").read_text(encoding="utf-8")
        + "services:\n  local:\n    ports:\n      - '${LOCAL_PORT}:80'\n",
        encoding="utf-8",
    )
    numbers = {p.port for p in scan_compose_files(str(tmp_path))}
    assert 9080 in numbers
    assert 18080 in numbers
    web = [p for p in scan_compose_files(str(tmp_path)) if p.port == 9080]
    assert {p.project_dir for p in web} == {"apps/web"}


def test_top_level_env_file_and_path_mapping(tmp_path):
    app = tmp_path / "app"
    app.mkdir()
    (app / "ports.env").write_text("WEB_PORT=9100\n", encoding="utf-8")
    (app / "compose.yml").write_text(
        "env_file:\n  - path: ports.env\n"
        "services:\n  web:\n    ports:\n      - '${WEB_PORT}:80'\n",
        encoding="utf-8",
    )
    assert 9100 in {p.port for p in scan_compose_files(str(tmp_path))}

    shared = tmp_path / "shared"
    other = tmp_path / "other"
    shared.mkdir()
    other.mkdir()
    (shared / "stack.env").write_text("DB_PORT=9101\n", encoding="utf-8")
    (shared / "ports.yml").write_text(
        "services:\n  db:\n    ports:\n      - '${DB_PORT}:5432'\n",
        encoding="utf-8",
    )
    (other / "compose.yml").write_text(
        "include:\n  - path: ../shared/ports.yml\n    env_file:\n      path: ../shared/stack.env\n",
        encoding="utf-8",
    )
    assert 9101 in {p.port for p in scan_compose_files(str(tmp_path))}


def test_compose_name_and_shared_include(tmp_path):
    shared = tmp_path / "shared"
    shared.mkdir()
    (shared / "ports.yml").write_text(
        "services:\n  db:\n    ports:\n      - '5432:5432'\n",
        encoding="utf-8",
    )
    for folder, name in (("wiki", "wiki-stack"), ("blog", "blog-stack")):
        d = tmp_path / folder
        d.mkdir()
        (d / "compose.yml").write_text(
            f"name: {name}\ninclude:\n  - ../shared/ports.yml\n",
            encoding="utf-8",
        )
    ports = [p for p in scan_compose_files(str(tmp_path)) if p.port == 5432]
    assert {p.project_dir for p in ports} == {"wiki", "blog"}
    assert {p.project_name for p in ports} == {"wiki-stack", "blog-stack"}


def test_include_path_list(tmp_path):
    shared = tmp_path / "shared"
    app = tmp_path / "app"
    shared.mkdir()
    app.mkdir()
    (shared / "a.yml").write_text(
        "services:\n  a:\n    ports:\n      - '7001:80'\n",
        encoding="utf-8",
    )
    (shared / "b.yml").write_text(
        "services:\n  b:\n    ports:\n      - '7002:80'\n",
        encoding="utf-8",
    )
    (app / "compose.yml").write_text(
        "include:\n  - path:\n      - ../shared/a.yml\n      - ../shared/b.yml\n",
        encoding="utf-8",
    )
    ports = [p for p in scan_compose_files(str(tmp_path)) if p.port in (7001, 7002)]
    assert {p.port for p in ports} == {7001, 7002}
    assert {p.project_dir for p in ports} == {"app"}


def test_include_path_glob(tmp_path):
    shared = tmp_path / "shared"
    app = tmp_path / "app"
    shared.mkdir()
    app.mkdir()
    (shared / "a.yml").write_text(
        "services:\n  a:\n    ports:\n      - '7101:80'\n",
        encoding="utf-8",
    )
    (shared / "b.yml").write_text(
        "services:\n  b:\n    ports:\n      - '7102:80'\n",
        encoding="utf-8",
    )
    (app / "compose.yml").write_text(
        "include:\n  - ../shared/*.yml\n",
        encoding="utf-8",
    )
    ports = {p.port for p in scan_compose_files(str(tmp_path)) if p.port in (7101, 7102)}
    assert ports == {7101, 7102}


def test_compose_extends_and_bom(tmp_path):
    common = tmp_path / "common.yml"
    common.write_text(
        "services:\n  base:\n    ports:\n      - '8080:80'\n",
        encoding="utf-8",
    )
    app = tmp_path / "app"
    app.mkdir()
    (app / "compose.yml").write_text(
        "\ufeffservices:\n"
        "  web:\n"
        "    extends:\n"
        "      file: ../common.yml\n"
        "      service: base\n"
        "    ports:\n"
        "      - '8443:443'\n"
        "  dns:\n"
        "    extends: hosttmpl\n"
        "  hosttmpl:\n"
        "    network_mode: host\n"
        "    expose:\n"
        "      - '53/udp'\n",
        encoding="utf-8",
    )
    ports = scan_compose_files(str(tmp_path))
    web = {p.port for p in ports if p.service_name == "web"}
    assert web == {8080, 8443}
    dns = [p for p in ports if p.service_name == "dns"]
    assert {p.port for p in dns} == {53}
    assert dns[0].protocol == "udp"
    assert dns[0].network_mode == "host"
    assert {p.project_dir for p in ports if p.service_name == "web"} == {"app"}


def test_ephemeral_and_invalid_host_ports():
    assert parse_short_port("0:80") == []
    assert parse_short_port("65536:80") == []
    assert parse_port_entry({"published": 0, "target": 80}) == []
    assert parse_expose_entry(0) == []
    assert parse_expose_entry("0") == []
    hosts = parse_short_port("0-2:80")
    assert [p["host_port"] for p in hosts] == [1, 2]
    attrs = {
        "HostConfig": {
            "NetworkMode": "bridge",
            "PortBindings": {
                "80/tcp": [{"HostIp": "0.0.0.0", "HostPort": "0"}],
            },
        },
        "NetworkSettings": {"Ports": {}},
        "Config": {"ExposedPorts": {}},
    }
    assert extract_ports(attrs) == []


def test_env_default_substitution():
    out = substitute_vars("ports: '${WEB_PORT:-8080}:80'", {})
    assert "8080:80" in out
    hyphen = substitute_vars("ports: '${NO_SUCH-9090}:80'", {})
    assert "9090:80" in hyphen


def test_env_empty_uses_colon_default_only():
    colon = substitute_vars("ports: '${WEB_PORT:-8080}:80'", {"WEB_PORT": ""})
    assert "8080:80" in colon
    hyphen = substitute_vars("ports: '${WEB_PORT-9090}:80'", {"WEB_PORT": ""})
    assert hyphen == "ports: ':80'"
    assert substitute_vars("cmd: echo $$HOME", {}) == "cmd: echo $HOME"
    assert substitute_vars("x: $${unset}", {}) == "x: ${unset}"


def test_proc_tcp_and_udp():
    tcp = (
        "   0: 00000000:0050 00000000:0000 0A 00000000:00000000 "
        "00:00000000 00000000     0        0 12345 1 0000000000000000 00"
    )
    lp = parse_proc_net_line(tcp, "tcp")
    assert lp is not None
    assert lp.port == 80
    assert lp.ip == "0.0.0.0"
    assert lp.inode == 12345

    udp = (
        "   0: 00000000:0035 00000000:0000 07 00000000:00000000 "
        "00:00000000 00000000     0        0 99 1 0000000000000000 00"
    )
    up = parse_proc_net_line(udp, "udp")
    assert up is not None
    assert up.port == 53
    assert up.protocol == "udp"


def test_ss_lines():
    tcp = 'tcp   LISTEN 0  4096  0.0.0.0:22  0.0.0.0:*  users:(("sshd",pid=1,fd=3))'
    lp = parse_ss_line(tcp)
    assert lp is not None
    assert lp.port == 22
    assert lp.process_name == "sshd"
    udp = "udp   UNCONN 0  0  0.0.0.0:53  0.0.0.0:*"
    up = parse_ss_line(udp)
    assert up is not None
    assert up.port == 53
    assert up.protocol == "udp"
    tcp4 = parse_ss_line("tcp4 LISTEN 0 128 127.0.0.1:22 0.0.0.0:*")
    assert tcp4 is not None
    assert tcp4.port == 22
    assert tcp4.ip == "127.0.0.1"


def test_normalize_ip():
    assert normalize_ip("::ffff:127.0.0.1") == "127.0.0.1"
    assert normalize_ip("*") == "0.0.0.0"
    assert normalize_ip("fe80::1%eth0") == "fe80::1"
    assert normalize_ip("::ffff:c0a8:10a") == "192.168.1.10"


def test_fill_process_names_from_proc(tmp_path):
    fd = tmp_path / "42" / "fd"
    fd.mkdir(parents=True)
    (tmp_path / "42" / "comm").write_text("sshd\n", encoding="utf-8")
    os.symlink("socket:[12345]", fd / "3")
    lp = ListeningPort(port=22, protocol="tcp", ip="0.0.0.0", inode=12345)
    _fill_process_names([lp], str(tmp_path))
    assert lp.process_name == "sshd"
    assert lp.pid == 42


def test_host_proc_available_skips_container_namespace(monkeypatch):
    monkeypatch.setattr(
        "backend.port_scanner.os.path.exists",
        lambda path: path in ("/proc/net/tcp", "/.dockerenv"),
    )
    assert host_proc_available() is False
    monkeypatch.setattr(
        "backend.port_scanner.os.path.exists",
        lambda path: path == "/host/proc/1/net/tcp",
    )
    assert host_proc_available() is True
    monkeypatch.setattr(
        "backend.port_scanner.os.path.exists",
        lambda path: path == "/proc/net/tcp",
    )
    assert host_proc_available() is True


def test_ss_ipv6_and_star():
    line = "tcp   LISTEN 0  4096  [::]:443  [::]:*"
    lp = parse_ss_line(line)
    assert lp is not None
    assert lp.port == 443
    assert lp.ip == "::"
    star = parse_ss_line("tcp LISTEN 0 128 *:22 *:*")
    assert star is not None
    assert star.port == 22
    star6 = parse_ss_line("tcp6 LISTEN 0 128 *:443 *:*")
    assert star6 is not None
    assert star6.port == 443
    assert star6.ip == "::"
    assert star6.protocol == "tcp6"
    assert parse_ss_line("tcp LISTEN 0 128 0.0.0.0:0 0.0.0.0:*") is None
    zero = (
        "   0: 00000000:0000 00000000:0000 0A 00000000:00000000 "
        "00:00000000 00000000     0        0 1 1 0000000000000000 00"
    )
    assert parse_proc_net_line(zero, "tcp") is None
    assert star.ip == "0.0.0.0"


def test_proc_tcp6():
    line = (
        "   0: 00000000000000000000000000000000:01BB "
        "00000000000000000000000000000000:0000 0A 00000000:00000000 "
        "00:00000000 00000000     0        0 7 1 0000000000000000 00"
    )
    lp = parse_proc_net_line(line, "tcp6")
    assert lp is not None
    assert lp.port == 443
    assert lp.ip == "::"
    assert lp.inode == 7


def test_extract_port_bindings_and_homepage():
    attrs = {
        "HostConfig": {
            "NetworkMode": "bridge",
            "PortBindings": {
                "8096/tcp": [{"HostIp": "127.0.0.1", "HostPort": "8096"}],
            },
        },
        "NetworkSettings": {"Ports": {}},
        "Config": {"ExposedPorts": {}},
    }
    ports = extract_ports(attrs)
    assert all(isinstance(row, PortMapping) for row in ports)
    assert ports[0].host_port == 8096
    assert ports[0].host_ip == "127.0.0.1"
    v6 = extract_ports({
        "HostConfig": {
            "NetworkMode": "bridge",
            "PortBindings": {
                "80/tcp": [{"HostIp": "[::1]", "HostPort": "8080"}],
            },
        },
        "NetworkSettings": {"Ports": {}},
        "Config": {"ExposedPorts": {}},
    })
    assert v6[0].host_ip == "::1"
    urls = extract_label_urls({
        "homepage.href": "http://photos.lan:2283",
        "traefik.http.routers.x.rule": "HostRegexp(`*.home.arpa`)",
    })
    assert "http://photos.lan:2283" in urls
    assert all("*" not in u for u in urls)


def test_env_var_without_default():
    out = substitute_vars("ports: '${WEB_PORT}:80'", {"WEB_PORT": "9090"})
    assert "9090:80" in out
    missing = substitute_vars("ports: '${NO_SUCH_PORT}:80'", {})
    assert "${NO_SUCH_PORT}:80" in missing


def test_compose_ignores_process_environment(monkeypatch):
    monkeypatch.setenv("WEB_PORT", "9090")
    monkeypatch.setenv("HOSTNAME", "port-light")
    assert "${WEB_PORT}:80" in substitute_vars("ports: '${WEB_PORT}:80'", {})
    assert "8080:80" in substitute_vars("ports: '${WEB_PORT:-8080}:80'", {})


def test_long_syntax_and_ipv4_host():
    assert parse_short_port("127.0.0.1:8080:80")[0]["host_port"] == 8080
    assert parse_short_port("127.0.0.1:8080:80")[0]["host_ip"] == "127.0.0.1"
    v6 = parse_short_port("[::1]:8080:80")[0]
    assert v6["host_port"] == 8080
    assert v6["host_ip"] == "::1"
    long_ip = parse_port_entry({"published": 9000, "target": 80, "host_ip": "10.0.0.5"})
    assert long_ip[0]["host_ip"] == "10.0.0.5"
    assert parse_port_entry({"published": "5353/udp", "target": 53})[0]["protocol"] == "udp"
    target_slash = parse_port_entry({"published": 5353, "target": "53/udp"})
    assert target_slash[0]["host_port"] == 5353
    assert target_slash[0]["container_port"] == 53
    assert target_slash[0]["protocol"] == "udp"
    host_udp = parse_port_entry({"target": "53/udp", "mode": "host"})
    assert host_udp[0]["host_port"] == 53
    assert host_udp[0]["protocol"] == "udp"
    assert parse_port_entry("not-a-port") == []
    assert parse_port_entry({"target": 80}) == []
    host_mode = parse_port_entry({"target": 8080, "mode": "host"})
    assert host_mode[0]["host_port"] == 8080
    assert host_mode[0]["container_port"] == 8080
    assert parse_port_entry({"published": 0, "target": 8080, "mode": "host"})[0]["host_port"] == 8080
    assert parse_port_entry({"published": "", "target": 8080, "mode": "host"})[0]["host_port"] == 8080
    proto_key = parse_port_entry({"53/udp": 53})
    assert proto_key[0]["host_port"] == 53
    assert proto_key[0]["protocol"] == "udp"
    attrs = {
        "HostConfig": {
            "NetworkMode": "host",
            "PortBindings": {},
        },
        "NetworkSettings": {"Ports": {}},
        "Config": {"ExposedPorts": {"53/udp": {}, "80/tcp": {}}},
    }
    ports = extract_ports(attrs)
    mapped = {(p.host_port, p.protocol) for p in ports}
    assert (53, "udp") in mapped
    assert (80, "tcp") in mapped

    urls = extract_label_urls({
        "traefik.http.routers.wiki.rule": "Host(`wiki.home.arpa`, `wiki.lan`)",
        "traefik.tcp.routers.db.rule": "HostSNI(`db.home.arpa`)",
        "caddy": "media.home.arpa",
    })
    assert "https://wiki.home.arpa" in urls
    assert "https://wiki.lan" in urls
    assert "https://db.home.arpa" in urls
    assert "https://media.home.arpa" in urls
    numbered = extract_label_urls({
        "caddy_0": "photos.home.arpa",
        "caddy_1": "files.home.arpa",
    })
    assert "https://photos.home.arpa" in numbered
    assert "https://files.home.arpa" in numbered
    disabled = extract_label_urls({
        "traefik.enable": "false",
        "traefik.http.routers.wiki.rule": "Host(`wiki.home.arpa`)",
        "homepage.href": "http://wiki.lan:3000",
    })
    assert all("wiki.home.arpa" not in u for u in disabled)
    assert "http://wiki.lan:3000" in disabled
    unraid = extract_label_urls({
        "net.unraid.docker.webui": "http://[IP]:[PORT:8096]/",
    })
    assert "http://localhost:8096" in unraid
    header = extract_label_urls({
        "traefik.http.routers.x.rule": "HostHeader(`photos.home.arpa`)",
    })
    assert "https://photos.home.arpa" in header
    caddy_dir = extract_label_urls({"caddy": "reverse_proxy localhost:8080"})
    assert caddy_dir == []
    proxied = extract_label_urls(
        {},
        ["VIRTUAL_HOST=wiki.lan,wiki.home.arpa", "LETSENCRYPT_HOST=wiki.lan"],
    )
    assert "https://wiki.lan" in proxied
    assert "https://wiki.home.arpa" in proxied
    vurls, vport = extract_nginx_vhosts(
        {},
        ["VIRTUAL_HOST=wiki.lan", "VIRTUAL_PORT=8080"],
    )
    assert vurls == ["https://wiki.lan"]
    assert vport == 8080
    defaulted, default_port = extract_nginx_vhosts({}, ["VIRTUAL_HOST=wiki.lan"])
    assert defaulted == ["https://wiki.lan"]
    assert default_port == 80
    assert extract_label_urls(
        {"VIRTUAL_HOST": "wiki.lan"},
        include_nginx=False,
    ) == []


def test_compose_override_file(tmp_path):
    app = tmp_path / "media"
    app.mkdir()
    (app / "compose.yml").write_text(
        "services:\n  jellyfin:\n    ports:\n      - '8096:8096'\n",
        encoding="utf-8",
    )
    (app / "compose.override.yml").write_text(
        "services:\n  jellyfin:\n    ports:\n      - '8920:8920'\n",
        encoding="utf-8",
    )
    numbers = {p.port for p in scan_compose_files(str(tmp_path))}
    assert 8096 in numbers
    assert 8920 in numbers


def test_host_network_expose(tmp_path):
    app = tmp_path / "dns"
    app.mkdir()
    (app / "compose.yml").write_text(
        "services:\n"
        "  adguard:\n"
        "    network_mode: host\n"
        "    expose:\n"
        "      - '53/udp'\n"
        "      - 80\n"
        "  bridged:\n"
        "    expose:\n"
        "      - '9000'\n",
        encoding="utf-8",
    )
    found = {(p.port, p.protocol, p.network_mode) for p in scan_compose_files(str(tmp_path))}
    assert (53, "udp", "host") in found
    assert (80, "tcp", "host") in found
    assert all(p != 9000 for p, _, _ in found)
    assert parse_expose_entry("53/udp")[0]["host_port"] == 53
    assert parse_expose_entry("8080:80") == []
    assert parse_expose_entry(53)[0]["protocol"] == "tcp"


def test_env_file_strips_utf8_bom(tmp_path):
    app = tmp_path / "web"
    app.mkdir()
    (app / ".env").write_bytes(b"\xef\xbb\xbfexport WEB_PORT=7777\n")
    (app / "compose.yml").write_text(
        "services:\n  web:\n    ports:\n      - '${WEB_PORT}:80'\n",
        encoding="utf-8",
    )
    numbers = {p.port for p in scan_compose_files(str(tmp_path))}
    assert 7777 in numbers


def test_label_urls_reject_javascript():
    assert safe_http_url("javascript:alert(1)") is None
    assert safe_http_url("/relative") is None
    assert safe_http_url("http://photos.lan:2283") == "http://photos.lan:2283"
    assert safe_http_url("https://nas:192.168.1.10") is None
    assert extract_label_urls({"homepage.href": "javascript:alert(1)"}) == []


def test_compose_occupancy_gaps(tmp_path):
    apps = tmp_path / "apps" / "wiki"
    other = tmp_path / "other" / "wiki"
    apps.mkdir(parents=True)
    other.mkdir(parents=True)
    (apps / "compose.yml").write_text(
        "services:\n  wiki:\n    ports:\n      - '3000:80'\n",
        encoding="utf-8",
    )
    (other / "compose.yml").write_text(
        "services:\n  wiki:\n    ports:\n      - '3000:80'\n",
        encoding="utf-8",
    )
    ports = [p for p in scan_compose_files(str(tmp_path)) if p.port == 3000]
    assert {p.project_dir for p in ports} == {"apps/wiki", "other/wiki"}

    prod = tmp_path / "stack"
    prod.mkdir()
    (prod / "compose.prod.yml").write_text(
        "services:\n  api:\n    ports:\n      - '4000:80'\n"
        "    deploy:\n      ports:\n        - published: 4001\n          target: 80\n",
        encoding="utf-8",
    )
    numbers = {p.port for p in scan_compose_files(str(tmp_path / "stack"))}
    assert 4000 in numbers
    assert 4001 in numbers

    mapped = tmp_path / "map"
    mapped.mkdir()
    (mapped / "compose.yml").write_text(
        "services:\n  web:\n    ports:\n      - 8080: 80\n      - '8081:80/TCP'\n",
        encoding="utf-8",
    )
    mapped_ports = {p.port: p.protocol for p in scan_compose_files(str(tmp_path / "map"))}
    assert mapped_ports[8080] == "tcp"
    assert mapped_ports[8081] == "tcp"

    sidecar = tmp_path / "ns"
    sidecar.mkdir()
    (sidecar / "compose.yml").write_text(
        "services:\n"
        "  vpn:\n    network_mode: host\n    ports:\n      - '51820:51820/udp'\n"
        "    expose:\n      - '41641/udp'\n"
        "  helper:\n    network_mode: service:vpn\n    ports:\n      - '9999:80'\n",
        encoding="utf-8",
    )
    ns_ports = {p.port for p in scan_compose_files(str(tmp_path / "ns"))}
    assert 51820 not in ns_ports
    assert 9999 not in ns_ports
    assert 41641 in ns_ports

    tagged = tmp_path / "tags"
    tagged.mkdir()
    (tagged / "compose.yml").write_text(
        "services:\n  web:\n    ports: !reset\n      - '6000:80'\n",
        encoding="utf-8",
    )
    assert 6000 in {p.port for p in scan_compose_files(str(tmp_path / "tags"))}

    bad = tmp_path / "mixed"
    good = bad / "ok"
    junk = bad / "junk"
    good.mkdir(parents=True)
    junk.mkdir()
    (junk / "compose.yml").write_bytes(b"\xff\xfe services: {}\n")
    (good / "compose.yml").write_text(
        "services:\n  web:\n    ports:\n      - '6100:80'\n",
        encoding="utf-8",
    )
    assert 6100 in {p.port for p in scan_compose_files(str(tmp_path / "mixed"))}


def test_required_env_and_extends_env(tmp_path):
    assert "7200:80" in substitute_vars("ports: '${MUST_PORT:?missing}:80'", {"MUST_PORT": "7200"})
    with pytest.raises(ComposeWouldFail):
        substitute_vars("ports: '${NOPE:?missing}:80'", {})
    assert substitute_vars("ports: '${NOPE:?missing}:80'", {}, required=False) == "ports: ':80'"
    assert "7300:80" in substitute_vars("ports: '${MUST_PORT?missing}:80'", {"MUST_PORT": "7300"})
    with pytest.raises(ComposeWouldFail):
        substitute_vars("ports: '${ABSENT?missing}:80'", {})
    assert substitute_vars("ports: '${EMPTY?missing}:80'", {"EMPTY": ""}) == "ports: ':80'"

    base = tmp_path / "lib"
    app = tmp_path / "app"
    base.mkdir()
    app.mkdir()
    (base / ".env").write_text("BASE_PORT=7400\n", encoding="utf-8")
    (base / "common.yml").write_text(
        "services:\n  base:\n    ports:\n      - '${BASE_PORT}:80'\n",
        encoding="utf-8",
    )
    (app / "compose.yml").write_text(
        "services:\n  web:\n    extends:\n      file: ../lib/common.yml\n      service: base\n",
        encoding="utf-8",
    )
    assert 7400 in {p.port for p in scan_compose_files(str(tmp_path))}

    env_base = tmp_path / "lib2"
    env_app = tmp_path / "app2"
    env_base.mkdir()
    env_app.mkdir()
    (env_base / "ports.env").write_text("WEB_PORT=7411\n", encoding="utf-8")
    (env_base / "common.yml").write_text(
        "env_file: ports.env\nservices:\n  base:\n    ports:\n      - '${WEB_PORT}:80'\n",
        encoding="utf-8",
    )
    (env_app / "compose.yml").write_text(
        "services:\n  web:\n    extends:\n      file: ../lib2/common.yml\n      service: base\n",
        encoding="utf-8",
    )
    assert 7411 in {p.port for p in scan_compose_files(str(tmp_path))}


def test_scan_parses_each_compose_file_once(tmp_path, monkeypatch):
    shared = tmp_path / "shared"
    shared.mkdir()
    (shared / "base.yml").write_text(
        "services:\n  s:\n    ports: ['7700:80']\n",
        encoding="utf-8",
    )
    appdir = tmp_path / "app"
    appdir.mkdir()
    (appdir / "compose.yml").write_text(
        "include:\n  - ../shared/base.yml\nservices:\n  web:\n    ports: ['7710:80']\n",
        encoding="utf-8",
    )
    from backend import compose_scanner as cs

    counts: dict[str, int] = {}
    real = cs._compose_doc_uncached

    def counting(filepath, *a, **kw):
        name = os.path.basename(str(filepath))
        counts[name] = counts.get(name, 0) + 1
        return real(filepath, *a, **kw)

    monkeypatch.setattr(cs, "_compose_doc_uncached", counting)
    scan = cs.scan_compose_tree(str(tmp_path))
    assert {p.port for p in scan.ports} == {7700, 7710}
    # Without the per-scan cache, base.yml was loaded for include discovery,
    # macvlan names, and service parsing — three loads for one file.
    assert counts == {"compose.yml": 1, "base.yml": 1}


def test_broken_base_compose_file_marks_incomplete(tmp_path):
    good = tmp_path / "good"
    bad = tmp_path / "bad"
    good.mkdir()
    bad.mkdir()
    (good / "compose.yml").write_text(
        "services:\n  web:\n    ports: ['7610:80']\n",
        encoding="utf-8",
    )
    (bad / "compose.yml").write_text(
        "services:\n  web:\n  - ports: [oops\n",
        encoding="utf-8",
    )
    scan = scan_compose_tree(str(tmp_path))
    assert scan.incomplete is True
    assert {p.port for p in scan.ports} == {7610}


def test_compose_would_fail_skips_project_not_siblings(tmp_path):
    ok = tmp_path / "ok"
    bad = tmp_path / "bad"
    ok.mkdir()
    bad.mkdir()
    (ok / "compose.yml").write_text(
        "services:\n  web:\n    ports: ['7600:80']\n",
        encoding="utf-8",
    )
    (bad / "compose.yml").write_text(
        "services:\n"
        "  keep:\n    ports: ['7500:80']\n"
        "  web:\n    ports: ['${MUST:?missing}:80']\n",
        encoding="utf-8",
    )
    scan = scan_compose_tree(str(tmp_path))
    assert scan.incomplete is True
    assert {p.port for p in scan.ports} == {7600}

    filled = tmp_path / "filled"
    filled.mkdir()
    (filled / "ports.env").write_text("MUST=7511\n", encoding="utf-8")
    (filled / "compose.yml").write_text(
        "env_file: ports.env\n"
        "services:\n  web:\n    ports: ['${MUST:?missing}:80']\n",
        encoding="utf-8",
    )
    assert 7511 in {p.port for p in scan_compose_files(str(filled))}

    optional = tmp_path / "optional"
    optional.mkdir()
    (optional / "compose.yml").write_text(
        "env_file:\n  - path: missing.env\n    required: false\n"
        "services:\n  web:\n    ports: ['7900:80']\n",
        encoding="utf-8",
    )
    opt_scan = scan_compose_tree(str(optional))
    assert opt_scan.incomplete is False
    assert {p.port for p in opt_scan.ports} == {7900}

    required = tmp_path / "required"
    required.mkdir()
    (required / "compose.yml").write_text(
        "env_file: missing.env\n"
        "services:\n  web:\n    ports: ['7910:80']\n",
        encoding="utf-8",
    )
    req_scan = scan_compose_tree(str(required))
    assert req_scan.incomplete is True
    assert req_scan.ports == []

    parent = tmp_path / "parent"
    parent.mkdir()
    (parent / "compose.yml").write_text(
        "include:\n  - ./gone.yml\n"
        "services:\n  web:\n    ports: ['7700:80']\n",
        encoding="utf-8",
    )
    inc_scan = scan_compose_tree(str(parent))
    assert inc_scan.incomplete is True
    assert inc_scan.ports == []

    svc = tmp_path / "svcenv"
    svc.mkdir()
    (svc / "compose.yml").write_text(
        "services:\n  web:\n    env_file: gone.env\n    ports: ['7930:80']\n",
        encoding="utf-8",
    )
    svc_scan = scan_compose_tree(str(svc))
    assert svc_scan.incomplete is True
    assert svc_scan.ports == []

    nested = tmp_path / "data" / "wiki"
    nested.mkdir(parents=True)
    (nested / "compose.yml").write_text(
        "services:\n  web:\n    ports: ['7800:80']\n",
        encoding="utf-8",
    )
    assert 7800 in {p.port for p in scan_compose_files(str(tmp_path / "data"))}


def test_traefik_http_entrypoint_and_caddy_scheme():
    http_only = extract_label_urls({
        "traefik.http.routers.wiki.rule": "Host(`wiki.lan`)",
        "traefik.http.routers.wiki.entrypoints": "web",
    })
    assert "http://wiki.lan" in http_only
    assert "https://wiki.lan" not in http_only
    regexp = extract_label_urls({
        "traefik.http.routers.x.rule": "HostRegexp(`^foo\\.bar$`)",
    })
    assert regexp == []
    caddy = extract_label_urls({"caddy": "http://media.home.arpa"})
    assert "http://media.home.arpa" in caddy


def test_empty_host_proc_is_authoritative(monkeypatch):
    from backend import port_scanner as ps
    monkeypatch.setattr(ps.os.path, "exists", lambda path: path == "/host/proc/1/net/tcp")
    monkeypatch.setattr(ps, "_read_proc_net_file", lambda path, proto: [])
    monkeypatch.setattr(ps, "_fill_process_names", lambda ports, root, **kwargs: None)

    def boom():
        raise FileNotFoundError("ss")

    monkeypatch.setattr(ps, "_scan_with_ss", boom)
    monkeypatch.setattr(
        ps, "_scan_with_proc",
        lambda: [ListeningPort(port=80, protocol="tcp", ip="0.0.0.0")],
    )
    assert ps.scan_listening_ports() == []


def test_fill_process_names_prefers_known_pids(tmp_path):
    for i in range(1, 40):
        fd = tmp_path / str(i) / "fd"
        fd.mkdir(parents=True)
        (tmp_path / str(i) / "comm").write_text("other\n", encoding="utf-8")
        os.symlink("socket:[1]", fd / "3")
    fd = tmp_path / "99" / "fd"
    fd.mkdir(parents=True)
    (tmp_path / "99" / "comm").write_text("sshd\n", encoding="utf-8")
    os.symlink("socket:[12345]", fd / "3")
    lp = ListeningPort(port=22, protocol="tcp", ip="0.0.0.0", inode=12345)
    _fill_process_names([lp], str(tmp_path), budget_s=0.0, prefer_pids=[99])
    assert lp.process_name == "sshd"
    assert lp.pid == 99


def test_descendant_pids_walks_children_file(tmp_path):
    for pid, kids in ((1, "2 3"), (2, ""), (3, "4"), (4, "")):
        task = tmp_path / str(pid) / "task" / str(pid)
        task.mkdir(parents=True)
        (task / "children").write_text(kids + "\n", encoding="utf-8")
    assert descendant_pids(1, str(tmp_path)) == [1, 2, 3, 4]


def test_macvlan_includes_ipv6(monkeypatch):
    monkeypatch.setattr(
        "backend.docker_scanner._network_driver",
        lambda client, nid: "macvlan",
    )
    extra = _macvlan_ports(None, {
        "NetworkSettings": {"Networks": {"lan": {
            "NetworkID": "abc",
            "IPAddress": "",
            "GlobalIPv6Address": "fd12::10",
        }}},
        "Config": {"ExposedPorts": {"80/tcp": {}}},
    }, [])
    assert extra[0].host_ip == "fd12::10"
    assert extra[0].host_port == 80
    both = _macvlan_ports(None, {
        "NetworkSettings": {"Networks": {"lan": {
            "NetworkID": "abc",
            "IPAddress": "10.0.0.9",
            "GlobalIPv6Address": "fd12::10",
        }}},
        "Config": {"ExposedPorts": {"443/tcp": {}}},
    }, [])
    ips = {row.host_ip for row in both}
    assert ips == {"10.0.0.9", "fd12::10"}


def test_container_joiner_follows_host_netns():
    vpn = ContainerInfo(name="vpn", status="running", image="vpn", network_mode="host", container_id="abc123def456")
    helper = ContainerInfo(
        name="helper", status="running", image="helper",
        network_mode="container:vpn",
    )
    by_name = {"vpn": vpn, "helper": helper}
    by_id = {"abc123def456": vpn, "abc123def456"[:12]: vpn}
    assert _network_is_host_netns("host", by_name, by_id) is True
    assert _network_is_host_netns("container:vpn", by_name, by_id) is True
    assert _network_is_host_netns("container:abc123def456", by_name, by_id) is True
    assert _network_is_host_netns("bridge", by_name, by_id) is False
    other = ContainerInfo(name="web", status="running", image="web", network_mode="bridge", container_id="fff")
    by_name["web"] = other
    by_id["fff"] = other
    assert _network_is_host_netns("container:web", by_name, by_id) is False


def test_compose_scan_reports_file_cap(tmp_path):
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    (tmp_path / "a" / "compose.yml").write_text(
        "services:\n  a:\n    ports: ['8001:80']\n", encoding="utf-8",
    )
    (tmp_path / "b" / "compose.yml").write_text(
        "services:\n  b:\n    ports: ['8002:80']\n", encoding="utf-8",
    )
    scan = scan_compose_tree(str(tmp_path), max_files=1)
    assert scan.truncated is True
    assert scan.files_scanned == 1
    assert len({p.port for p in scan.ports}) == 1
    full = scan_compose_tree(str(tmp_path), max_files=10)
    assert full.truncated is False
    assert {p.port for p in full.ports} == {8001, 8002}


def test_extends_reset_replaces_parent_ports(tmp_path):
    (tmp_path / "compose.yml").write_text(
        "services:\n"
        "  base:\n    ports:\n      - '8080:80'\n      - '8081:80'\n"
        "  web:\n    extends: base\n    ports: !reset\n      - '9090:80'\n",
        encoding="utf-8",
    )
    ports = scan_compose_files(str(tmp_path))
    web = {p.port for p in ports if p.service_name == "web"}
    base = {p.port for p in ports if p.service_name == "base"}
    assert web == {9090}
    assert base == {8080, 8081}


def test_missing_host_pid1_tcp_does_not_fall_through(monkeypatch):
    from backend import port_scanner as ps
    monkeypatch.setattr(ps.os.path, "exists", lambda path: path == "/host/proc")
    monkeypatch.setattr(
        ps, "_scan_with_ss",
        lambda: [ListeningPort(port=80, protocol="tcp", ip="0.0.0.0")],
    )
    monkeypatch.setattr(
        ps, "_scan_with_proc",
        lambda: [ListeningPort(port=443, protocol="tcp", ip="0.0.0.0")],
    )
    with pytest.raises(ps.ScanUnavailable):
        ps.scan_listening_ports()


def test_dual_stack_empty_hostport_copies_sibling():
    attrs = {
        "HostConfig": {"NetworkMode": "bridge", "PortBindings": {}},
        "NetworkSettings": {"Ports": {
            "80/tcp": [
                {"HostIp": "0.0.0.0", "HostPort": "32768"},
                {"HostIp": "::", "HostPort": ""},
            ],
        }},
        "Config": {"ExposedPorts": {}},
    }
    ports = extract_ports(attrs)
    ips = {p.host_ip for p in ports if p.host_port == 32768}
    assert ips == {"0.0.0.0", "::"}


def test_ephemeral_binding_filled_from_network_settings():
    attrs = {
        "HostConfig": {
            "NetworkMode": "bridge",
            "PortBindings": {"80/tcp": [{"HostIp": "0.0.0.0", "HostPort": "0"}]},
        },
        "NetworkSettings": {
            "Ports": {"80/tcp": [{"HostIp": "0.0.0.0", "HostPort": "32768"}]},
        },
        "Config": {"ExposedPorts": {}},
    }
    assert {p.host_port for p in extract_ports(attrs)} == {32768}


def test_macvlan_secondary_and_prefixed_ipv6(monkeypatch):
    monkeypatch.setattr(
        "backend.docker_scanner._network_driver",
        lambda client, nid: "ipvlan",
    )
    extra = _macvlan_ports(None, {
        "NetworkSettings": {"Networks": {"lan": {
            "NetworkID": "abc",
            "IPAddress": "10.0.0.9",
            "IPv6Address": "fd12::10/64",
            "SecondaryIPAddresses": [{"Addr": "10.0.0.10/24"}],
        }}},
        "Config": {"ExposedPorts": {"80/tcp": {}}},
    }, [])
    ips = {row.host_ip for row in extra}
    assert ips == {"10.0.0.9", "fd12::10", "10.0.0.10"}


def test_compose_macvlan_and_ns_host(tmp_path):
    (tmp_path / "compose.yml").write_text(
        "networks:\n"
        "  lan:\n    driver: macvlan\n"
        "  backend:\n    driver: bridge\n"
        "services:\n"
        "  cam:\n"
        "    networks:\n"
        "      lan:\n        ipv4_address: 192.168.1.50\n"
        "    expose:\n      - '8080'\n"
        "    ports:\n      - '9000:80'\n"
        "  db:\n"
        "    networks:\n"
        "      backend:\n        ipv4_address: 172.18.0.10\n"
        "    expose:\n      - '5432'\n"
        "  vpn:\n"
        "    network_mode: ns:/proc/1/ns/net\n"
        "    expose:\n      - '41641/udp'\n",
        encoding="utf-8",
    )
    ports = scan_compose_files(str(tmp_path))
    cam = [p for p in ports if p.service_name == "cam"]
    assert {p.port for p in cam if p.host_ip is None} == {9000}
    lan = {(p.port, p.host_ip) for p in cam if p.host_ip}
    assert (8080, "192.168.1.50") in lan
    assert (80, "192.168.1.50") in lan
    assert not any(p.port == 5432 for p in ports)
    vpn = [p for p in ports if p.service_name == "vpn"]
    assert len(vpn) == 1
    assert vpn[0].port == 41641
    assert vpn[0].protocol == "udp"


def test_compose_macvlan_from_include_and_extends(tmp_path):
    stack = tmp_path / "stack"
    stack.mkdir()
    (stack / "networks.yml").write_text(
        "networks:\n  lan:\n    driver: ipvlan\n",
        encoding="utf-8",
    )
    (stack / "base.yml").write_text(
        "services:\n  cam:\n    expose:\n      - '80'\n",
        encoding="utf-8",
    )
    (stack / "compose.yml").write_text(
        "include:\n  - networks.yml\n"
        "services:\n"
        "  cam:\n"
        "    extends:\n"
        "      file: base.yml\n"
        "      service: cam\n"
        "    networks:\n"
        "      lan:\n        ipv4_address: 10.0.0.9\n",
        encoding="utf-8",
    )
    ports = scan_compose_files(str(stack))
    cam = [p for p in ports if p.service_name == "cam"]
    assert {(p.port, p.host_ip) for p in cam} == {(80, "10.0.0.9")}

    other = tmp_path / "other"
    other.mkdir()
    (other / "common.yml").write_text(
        "networks:\n  lan:\n    driver: macvlan\n"
        "services:\n"
        "  cam:\n    expose:\n      - '8080'\n"
        "    networks:\n      lan:\n        ipv4_address: 192.168.1.50\n",
        encoding="utf-8",
    )
    (other / "compose.yml").write_text(
        "services:\n  cam:\n    extends:\n      file: common.yml\n      service: cam\n",
        encoding="utf-8",
    )
    inherited = scan_compose_files(str(other))
    row = [p for p in inherited if p.port == 8080]
    assert any(p.host_ip == "192.168.1.50" for p in row)


def test_host_netns_mode_paths():
    assert is_host_netns_mode("host") is True
    assert is_host_netns_mode("ns:/proc/1/ns/net") is True
    assert is_host_netns_mode("ns:/host/proc/1/ns/net") is True
    assert is_host_netns_mode("ns:/var/run/docker/netns/abc") is False
    assert is_host_netns_mode("bridge") is False
    attrs = {
        "HostConfig": {"NetworkMode": "ns:/proc/1/ns/net", "PortBindings": {}},
        "NetworkSettings": {"Ports": {}},
        "Config": {"ExposedPorts": {"53/udp": {}}},
    }
    mapped = {(p.host_port, p.protocol) for p in extract_ports(attrs)}
    assert (53, "udp") in mapped


def test_untrusted_listen_skips_ss_and_proc(monkeypatch):
    from backend import port_scanner as ps
    monkeypatch.setattr(ps, "_scan_with_host_proc", lambda prefer_pids=None: None)
    monkeypatch.setattr(ps, "host_listen_trusted", lambda: False)
    monkeypatch.setattr(
        ps, "_scan_with_ss",
        lambda: [ListeningPort(port=80, protocol="tcp", ip="0.0.0.0")],
    )
    monkeypatch.setattr(
        ps, "_scan_with_proc",
        lambda prefer_pids=None: [ListeningPort(port=443, protocol="tcp", ip="0.0.0.0")],
    )
    with pytest.raises(ps.ScanUnavailable):
        ps.scan_listening_ports()


def test_scan_containers_marks_client_missing(monkeypatch):
    from backend import docker_scanner as ds
    monkeypatch.setattr(ds, "_docker_client", lambda: None)
    marked = []
    monkeypatch.setattr(ds, "_mark_available", lambda ok: marked.append(ok))
    with pytest.raises(ds.ScanUnavailable):
        ds.scan_containers()
    assert marked == [False]


def test_scan_containers_ignores_ephemeral_removed_container_and_fails_on_daemon_error(monkeypatch):
    import docker.errors
    from docker.models.containers import ContainerCollection
    from backend import degradations, docker_scanner as ds

    steady_attrs = {
        "Id": "steady-111111111111",
        "Name": "/steady",
        "State": {"Status": "running", "Pid": 0},
        "Config": {"Image": "nginx:alpine", "Labels": {}},
        "HostConfig": {
            "NetworkMode": "bridge",
            "PortBindings": {"80/tcp": [{"HostIp": "0.0.0.0", "HostPort": "8080"}]},
        },
        "NetworkSettings": {"Ports": {}, "Networks": {}},
    }

    class FakeLowLevelApi:
        def __init__(self, *, fail_daemon: bool = False):
            self.fail_daemon = fail_daemon

        def containers(self, **_kwargs):
            if self.fail_daemon:
                raise docker.errors.APIError("daemon down")
            return [{"Id": "ephemeral-000000000000"}, {"Id": "steady-111111111111"}]

        def inspect_container(self, cid):
            if cid == "ephemeral-000000000000":
                raise docker.errors.NotFound("No such container")
            return steady_attrs

    class FakeClient:
        def __init__(self, *, fail_daemon: bool = False):
            self.api = FakeLowLevelApi(fail_daemon=fail_daemon)
            self.containers = ContainerCollection(client=self)

    marked = []
    dropped = []
    monkeypatch.setattr(ds, "_mark_available", lambda ok: marked.append(ok))
    monkeypatch.setattr(ds, "_drop_client", lambda: dropped.append(True))

    monkeypatch.setattr(ds, "_docker_client", lambda: FakeClient())
    found = ds.scan_containers()
    assert [c.name for c in found] == ["steady"]
    assert [(p.host_port, p.container_port, p.protocol) for p in found[0].ports] == [(8080, 80, "tcp")]
    assert marked == [True]
    assert dropped == []

    degradations.reset()
    monkeypatch.setattr(ds, "_docker_client", lambda: FakeClient(fail_daemon=True))
    with pytest.raises(ds.ScanUnavailable):
        ds.scan_containers()
    assert dropped == [True]
    assert any(d["source"] == "docker" for d in degradations.recent())


@pytest.mark.parametrize(
    "line,expected",
    [
        (
            'tcp   LISTEN 0  128  [fe80::1]%eth0:53  [::]:*  users:(("dnsmasq",pid=42,fd=6))',
            (53, "tcp6", "fe80::1", "dnsmasq", 42),
        ),
        (
            "udp   UNCONN 0  0    [fe80::1]%eth0:53  [::]:*",
            (53, "udp6", "fe80::1", None, None),
        ),
        (
            "tcp   LISTEN 0  128  [::1]%lo:5353  [::]:*",
            (5353, "tcp6", "::1", None, None),
        ),
        (
            "udp   UNCONN 0  0    [::1]%lo:5353  [::]:*",
            (5353, "udp6", "::1", None, None),
        ),
        (
            "tcp   LISTEN 0  128  [fe80::1%eth0]:53  [::]:*",
            (53, "tcp6", "fe80::1", None, None),
        ),
        (
            "tcp   LISTEN 0  128  fe80::1%eth0:53  :::*",
            (53, "tcp6", "fe80::1", None, None),
        ),
        (
            "udp   UNCONN 0  0    127.0.0.53%lo:53  0.0.0.0:*",
            (53, "udp", "127.0.0.53", None, None),
        ),
        (
            "tcp   LISTEN 0  128  127.0.0.53%lo:53  0.0.0.0:*",
            (53, "tcp", "127.0.0.53", None, None),
        ),
        (
            "tcp   LISTEN 0  128  [fe80::1]%eth0:0:53  [::]:*",
            (53, "tcp6", "fe80::1", None, None),
        ),
        (
            "tcp   LISTEN 0  128  [fe80::1]%eth0:ssh  [::]:*",
            (22, "tcp6", "fe80::1", None, None),
        ),
        (
            "tcp   LISTEN 0  128  ::1:5353  :::*",
            (5353, "tcp6", "::1", None, None),
        ),
        (
            "tcp   LISTEN 0  128  [::]%eth0:443  [::]:*",
            (443, "tcp6", "::", None, None),
        ),
        (
            "tcp   LISTEN 0  128  0.0.0.0%eth0:80  0.0.0.0:*",
            (80, "tcp", "0.0.0.0", None, None),
        ),
        (
            "tcp6  LISTEN 0  128  *%eth0:443  *:*",
            (443, "tcp6", "::", None, None),
        ),
    ],
)
def test_ss_scoped_listeners(line, expected):
    lp = parse_ss_line(line)
    assert lp is not None
    assert (lp.port, lp.protocol, lp.ip, lp.process_name, lp.pid) == expected


@pytest.mark.parametrize(
    "line",
    [
        "tcp   LISTEN 0  128  [fe80::1]garbage:53  [::]:*",
        "tcp   LISTEN 0  128  [fe80::1]  [::]:*",
        "tcp   LISTEN 0  128  [fe80::1]%eth0  [::]:*",
        "tcp   LISTEN 0  128  [fe80::1:53  [::]:*",
        "tcp   LISTEN 0  128  fe80::1]:53  [::]:*",
    ],
)
def test_ss_scoped_listeners_reject_malformed(line):
    assert parse_ss_line(line) is None


@pytest.mark.parametrize(
    "line,expected",
    [
        (
            "caddy  777 root  6u  IPv6 0x111  0t0  TCP [fe80::1%en0]:53 (LISTEN)",
            (53, "tcp6", "fe80::1"),
        ),
        (
            "mDNSRespo  401 root  20u  IPv6 0x222  0t0  UDP [fe80::1%en0]:5353",
            (5353, "udp6", "fe80::1"),
        ),
        (
            "caddy  777 root  6u  IPv6 0x111  0t0  TCP [fe80::1]%en0:53 (LISTEN)",
            (53, "tcp6", "fe80::1"),
        ),
        (
            "caddy  777 root  6u  IPv6 0x111  0t0  TCP fe80::1%en0:53 (LISTEN)",
            (53, "tcp6", "fe80::1"),
        ),
        (
            "dnsd  100 root  5u  IPv4 0x333  0t0  UDP 127.0.0.1%lo0:53",
            (53, "udp", "127.0.0.1"),
        ),
    ],
)
def test_lsof_scoped_listeners(line, expected):
    lp = parse_lsof_line(line)
    assert lp is not None
    assert (lp.port, lp.protocol, lp.ip) == expected


def test_compose_network_mode_preserves_target_case(tmp_path, monkeypatch):
    from backend import compose_scanner as cs

    assert cs._normalize_network_mode("HOST") == "host"
    assert cs._normalize_network_mode(" Bridge ") == "bridge"
    assert cs._normalize_network_mode("NONE") == "none"
    assert cs._normalize_network_mode("NS:/run/CustomNetNS/app") == "ns:/run/CustomNetNS/app"
    assert cs._normalize_network_mode("ns:/run/CustomNetNS/app") == "ns:/run/CustomNetNS/app"
    assert cs._normalize_network_mode("SERVICE:MyWeb") == "service:MyWeb"
    assert cs._normalize_network_mode("Container:MySidecar") == "container:MySidecar"
    assert cs._normalize_network_mode("MyCustomNet") == "MyCustomNet"
    assert cs._normalize_network_mode("") is None
    assert cs._normalize_network_mode(None) is None

    assert cs._is_shared_netns("service:MyWeb") is True
    assert cs._is_shared_netns("SERVICE:MyWeb") is True
    assert cs._is_shared_netns("container:MySidecar") is True
    assert cs._is_shared_netns("Container:MySidecar") is True
    assert cs._is_shared_netns("ns:/run/CustomNetNS/app") is False

    host_ns_file = tmp_path / "CustomNetNS" / "HostNet"
    host_ns_file.parent.mkdir()
    host_ns_file.write_text("", encoding="utf-8")

    # Simulate a case-sensitive bind-mounted host netns at a mixed-case path.
    real_is_host = cs.is_host_netns_mode
    seen_modes = []

    def check_host_mode(mode):
        seen_modes.append(mode)
        if mode == f"ns:{host_ns_file}":
            return True
        return real_is_host(mode)

    monkeypatch.setattr(cs, "is_host_netns_mode", check_host_mode)

    (tmp_path / "compose.yml").write_text(
        "services:\n"
        "  custom_ns:\n"
        "    network_mode: NS:/run/CustomNetNS/app\n"
        "    ports:\n      - '8080:80'\n"
        "  host_ns:\n"
        f"    network_mode: NS:{host_ns_file}\n"
        "    expose:\n      - '8081'\n"
        "  upper_host:\n"
        "    network_mode: HOST\n"
        "    expose:\n      - '8082'\n"
        "  joined_svc:\n"
        "    network_mode: SERVICE:MyWeb\n"
        "    ports:\n      - '8083:80'\n"
        "  joined_ctr:\n"
        "    network_mode: Container:MySidecar\n"
        "    ports:\n      - '8084:80'\n",
        encoding="utf-8",
    )

    ports = scan_compose_files(str(tmp_path))
    by_svc = {p.service_name: p for p in ports}
    assert set(by_svc) == {"custom_ns", "host_ns", "upper_host"}
    assert by_svc["custom_ns"].port == 8080
    assert by_svc["custom_ns"].network_mode == "ns:/run/CustomNetNS/app"
    assert by_svc["host_ns"].port == 8081
    assert by_svc["host_ns"].mapping_source == "expose"
    assert by_svc["host_ns"].network_mode == f"ns:{host_ns_file}"
    assert by_svc["upper_host"].port == 8082
    assert by_svc["upper_host"].network_mode == "host"
    assert f"ns:{host_ns_file}" in seen_modes



def test_unquoted_sexagesimal_ports_stay_strings(tmp_path):
    app = tmp_path / "ssh"
    app.mkdir()
    (app / "compose.yml").write_text(
        "services:\n"
        "  openssh:\n"
        "    ports:\n"
        "      - 22:22\n"
        "      - 8080:22\n"
        "      - 25:25\n",
        encoding="utf-8",
    )
    numbers = {p.port for p in scan_compose_files(str(tmp_path))}
    assert numbers == {22, 25, 8080}


def test_compose_multidoc_and_long_syntax_edges(tmp_path):
    app = tmp_path / "stack"
    app.mkdir()
    (app / "compose.yml").write_text(
        "services:\n  a:\n    ports:\n      - '8001:80'\n"
        "---\n"
        "services:\n  b:\n    ports:\n      - '8002:80'\n",
        encoding="utf-8",
    )
    assert {p.port for p in scan_compose_files(str(tmp_path))} == {8001, 8002}
    assert parse_port_entry({"published": 8080, "host_ip": "[::1]", "target": 80})[0]["host_ip"] == "::1"
    assert parse_port_entry({"published": 8080}) == []
    assert parse_short_port("8080:80:80") == []
    assert parse_expose_entry(53.0)[0]["host_port"] == 53
    assert parse_expose_entry(53.5) == []


def test_include_project_directory_and_nested_env(tmp_path):
    c1 = tmp_path / "case1"
    project = c1 / "project"
    lib = c1 / "lib"
    app = c1 / "app"
    for d in (project, lib, app):
        d.mkdir(parents=True)
    (project / "local.env").write_text("PORT=7002\n", encoding="utf-8")
    (lib / "local.env").write_text("PORT=9999\n", encoding="utf-8")
    (lib / "svc.yml").write_text(
        "env_file: local.env\nservices:\n  w:\n    ports:\n      - '${PORT}:80'\n",
        encoding="utf-8",
    )
    (app / "compose.yml").write_text(
        "include:\n  - path: ../lib/svc.yml\n    project_directory: ../project\n",
        encoding="utf-8",
    )
    assert {p.port for p in scan_compose_files(str(c1))} == {7002}

    c2 = tmp_path / "case2"
    commons = c2 / "commons"
    other = c2 / "other"
    for d in (commons, other):
        d.mkdir(parents=True)
    (commons / "stack.env").write_text("P=7103\n", encoding="utf-8")
    (commons / "ports.yml").write_text(
        "services:\n  nested:\n    ports:\n      - '${P}:80'\n",
        encoding="utf-8",
    )
    (commons / "stack.yml").write_text(
        "include:\n  - ports.yml\n",
        encoding="utf-8",
    )
    (other / "compose.yml").write_text(
        "include:\n  - path: ../commons/stack.yml\n    env_file: ../commons/stack.env\n",
        encoding="utf-8",
    )
    assert 7103 in {p.port for p in scan_compose_files(str(c2))}

    c3 = tmp_path / "case3"
    app3 = c3 / "app"
    commons3 = c3 / "commons"
    for d in (app3, commons3):
        d.mkdir(parents=True)
    (app3 / ".env").write_text("PORT=2222\n", encoding="utf-8")
    (commons3 / ".env").write_text("OTHER=9999\n", encoding="utf-8")
    (commons3 / "only.yml").write_text(
        "services:\n  x:\n    ports:\n      - '${PORT}:80'\n",
        encoding="utf-8",
    )
    (app3 / "compose.yml").write_text(
        "include:\n  - path: ../commons/only.yml\n    project_directory: .\n",
        encoding="utf-8",
    )
    assert {p.port for p in scan_compose_files(str(c3))} == {2222}


def test_project_directory_reroots_nested_include_and_extends(tmp_path):
    project = tmp_path / "project"
    lib = tmp_path / "lib"
    app = tmp_path / "app"
    for d in (project, lib, app):
        d.mkdir()
    (lib / "ports.yml").write_text(
        "services:\n  decoy:\n    ports:\n      - '9991:80'\n",
        encoding="utf-8",
    )
    (lib / "base.yml").write_text(
        "services:\n  web:\n    ports:\n      - '9992:80'\n",
        encoding="utf-8",
    )
    (project / "ports.yml").write_text(
        "services:\n  nested:\n    ports:\n      - '8101:80'\n",
        encoding="utf-8",
    )
    (project / "base.yml").write_text(
        "services:\n  web:\n    ports:\n      - '8102:80'\n",
        encoding="utf-8",
    )
    (lib / "stack.yml").write_text(
        "include:\n  - ports.yml\n"
        "services:\n  ext:\n    extends:\n      file: base.yml\n      service: web\n",
        encoding="utf-8",
    )
    (app / "compose.yml").write_text(
        "include:\n  - path: ../lib/stack.yml\n    project_directory: ../project\n",
        encoding="utf-8",
    )
    assert {p.port for p in scan_compose_files(str(tmp_path))} == {8101, 8102}


def test_services_override_and_reset_tags(tmp_path):
    app = tmp_path / "app"
    app.mkdir()
    (app / "compose.yml").write_text(
        "services:\n  web:\n    ports:\n      - '8080:80'\n"
        "  db:\n    ports:\n      - '5432:5432'\n",
        encoding="utf-8",
    )
    (app / "compose.override.yml").write_text(
        "services: !override\n  web:\n    ports:\n      - '9090:80'\n",
        encoding="utf-8",
    )
    assert {p.port for p in scan_compose_files(str(app))} == {9090}

    one = tmp_path / "one"
    one.mkdir()
    (one / "compose.yml").write_text(
        "services:\n  web:\n    ports:\n      - '8080:80'\n      - '8081:81'\n",
        encoding="utf-8",
    )
    (one / "compose.override.yml").write_text(
        "services:\n  web: !override\n    ports:\n      - '9190:80'\n",
        encoding="utf-8",
    )
    assert {p.port for p in scan_compose_files(str(one))} == {9190}

    tagged = tmp_path / "tagged"
    tagged.mkdir()
    (tagged / "compose.yml").write_text(
        "services: !override\n  web:\n    ports:\n      - '6060:80'\n",
        encoding="utf-8",
    )
    assert {p.port for p in scan_compose_files(str(tagged))} == {6060}


def test_deploy_ports_overlay_and_extends(tmp_path):
    app = tmp_path / "swarm"
    app.mkdir()
    (app / "compose.yml").write_text(
        "services:\n  web:\n    deploy:\n      ports:\n        - published: 4001\n          target: 80\n",
        encoding="utf-8",
    )
    (app / "compose.override.yml").write_text(
        "services:\n  web:\n    deploy:\n      ports: !reset\n        - published: 5001\n          target: 80\n",
        encoding="utf-8",
    )
    assert {p.port for p in scan_compose_files(str(app))} == {5001}

    child = tmp_path / "child"
    child.mkdir()
    (child / "compose.yml").write_text(
        "services:\n  web:\n    image: nginx\n",
        encoding="utf-8",
    )
    (child / "compose.override.yml").write_text(
        "services:\n  web:\n    deploy:\n      ports:\n        - published: 6001\n          target: 80\n",
        encoding="utf-8",
    )
    assert 6001 in {p.port for p in scan_compose_files(str(child))}

    ext = tmp_path / "ext"
    ext.mkdir()
    (ext / "compose.yml").write_text(
        "services:\n  base:\n    deploy:\n      ports:\n        - published: 7001\n          target: 80\n"
        "  web:\n    extends: base\n    deploy:\n      ports: !override\n"
        "        - published: 7002\n          target: 80\n",
        encoding="utf-8",
    )
    ports = {p.port for p in scan_compose_files(str(ext)) if p.service_name == "web"}
    assert ports == {7002}


def test_env_comments_and_plus_interpolation(tmp_path):
    env_path = tmp_path / ".env"
    env_path.write_text(
        'WEB_PORT=8080 # public\nPASS="a#b"\nHASH=\'c#d\'\n',
        encoding="utf-8",
    )
    env = _read_env_file(env_path)
    assert env["WEB_PORT"] == "8080"
    assert env["PASS"] == "a#b"
    assert env["HASH"] == "c#d"

    app = tmp_path / "app"
    app.mkdir()
    (app / ".env").write_text("WEB_PORT=8080 # public\n", encoding="utf-8")
    (app / "compose.yml").write_text(
        "services:\n  web:\n    ports:\n      - '${WEB_PORT}:80'\n",
        encoding="utf-8",
    )
    assert {p.port for p in scan_compose_files(str(app))} == {8080}

    assert substitute_vars("ports: '${HOST_PORT:+8080}:80'", {"HOST_PORT": "1"}) == "ports: '8080:80'"
    assert substitute_vars("ports: '${HOST_PORT:+8080}:80'", {}) == "ports: ':80'"
    assert substitute_vars("ports: '${WEB_PORT:-$FALLBACK}:80'", {"FALLBACK": "9090"}) == "ports: '9090:80'"
    assert substitute_vars("ports: '${OUTER:-${INNER}}:80'", {"INNER": "7070"}) == "ports: '7070:80'"
    assert substitute_vars("ports: '${FLAG+9090}:80'", {"FLAG": ""}) == "ports: '9090:80'"
    assert substitute_vars("ports: '${FLAG+9090}:80'", {}) == "ports: ':80'"
    # Nested error/alt operators and literal ?/+ inside defaults must not short-circuit outer variable names.
    assert substitute_vars(
        "ports: '${PORT:-${FALLBACK:?provide FALLBACK}}:80'",
        {"PORT": "18080", "FALLBACK": "19090"},
    ) == "ports: '18080:80'"
    assert substitute_vars(
        "ports: '${PORT:-${FALLBACK:?provide FALLBACK}}:80'",
        {"PORT": "18080"},
    ) == "ports: '18080:80'"
    assert substitute_vars(
        "ports: '${PORT:-${FALLBACK:?provide FALLBACK}}:80'",
        {"PORT": "", "FALLBACK": "19090"},
    ) == "ports: '19090:80'"
    with pytest.raises(ComposeWouldFail):
        substitute_vars("ports: '${PORT:-${FALLBACK:?provide FALLBACK}}:80'", {})
    assert substitute_vars("ports: '${A:-${B:+8080}}:80'", {"B": "1"}) == "ports: '8080:80'"
    assert substitute_vars("url: '${URL-http://host?k=v}'", {}) == "url: 'http://host?k=v'"
    assert substitute_vars("expr: '${EXPR-1+2}'", {}) == "expr: '1+2'"
    assert substitute_vars("x: '${FLAG:+ok?yes}'", {"FLAG": "1"}) == "x: 'ok?yes'"

    nested_app = tmp_path / "nested_fallback"
    nested_app.mkdir()
    (nested_app / ".env").write_text("PORT=18080\nFALLBACK=19090\n", encoding="utf-8")
    (nested_app / "compose.yml").write_text(
        "services:\n  web:\n    ports:\n      - '${PORT:-${FALLBACK:?provide FALLBACK}}:80'\n",
        encoding="utf-8",
    )
    nested_scan = scan_compose_tree(str(nested_app))
    assert nested_scan.incomplete is False
    assert [p.port for p in nested_scan.ports] == [18080]

    host_mode_entry = parse_port_entry({"published": 8080, "target": 80, "mode": "host"})
    assert host_mode_entry[0]["mode"] == "host"
    swarm_app = tmp_path / "swarm_mode"
    swarm_app.mkdir()
    (swarm_app / "compose.yml").write_text(
        "services:\n  web:\n    ports:\n      - target: 80\n        published: 8080\n        mode: host\n",
        encoding="utf-8",
    )
    swarm_ports = scan_compose_files(str(swarm_app))
    assert swarm_ports[0].publish_mode == "host"
    classified_swarm = classify(
        [], [], swarm_ports, [], hidden_ports=[],
        range_start=8080, range_end=8080, include_hidden=False, hidden_locked=False,
    )
    assert classified_swarm["ports"][0]["compose_configs"][0]["publish_mode"] == "host"


def test_compose_override_reset_replaces_base_ports(tmp_path):
    app = tmp_path / "media"
    app.mkdir()
    (app / "compose.yml").write_text(
        "services:\n  web:\n    ports:\n      - '8080:80'\n",
        encoding="utf-8",
    )
    (app / "compose.override.yml").write_text(
        "services:\n  web:\n    ports: !reset\n      - '9090:80'\n",
        encoding="utf-8",
    )
    numbers = {p.port for p in scan_compose_files(str(tmp_path))}
    assert numbers == {9090}
    lone = tmp_path / "orphan"
    lone.mkdir()
    (lone / "compose.override.yml").write_text(
        "services:\n  web:\n    ports:\n      - '7070:80'\n",
        encoding="utf-8",
    )
    assert 7070 in {p.port for p in scan_compose_files(str(lone))}


def test_ss_service_name_and_caddy_wildcard():
    ssh = parse_ss_line("tcp LISTEN 0 128 0.0.0.0:ssh 0.0.0.0:*")
    assert ssh is not None
    assert ssh.port == 22
    assert extract_label_urls({"caddy": "*.home.arpa"}) == []
    assert extract_label_urls({"caddy": "https://*.home.arpa"}) == []
    mapped = extract_label_urls(
        {"net.unraid.docker.webui": "http://[IP]:[PORT:8096]/"},
        ports=[PortMapping(host_port=18096, host_ip="0.0.0.0", container_port=8096, protocol="tcp")],
    )
    assert "http://localhost:18096" in mapped


def test_stopped_ephemeral_keeps_last_host_port():
    running = {
        "Id": "deadbeefstopped1",
        "State": {"Status": "running"},
        "HostConfig": {
            "NetworkMode": "bridge",
            "PortBindings": {"80/tcp": [{"HostIp": "0.0.0.0", "HostPort": "32768"}]},
        },
        "NetworkSettings": {
            "Ports": {"80/tcp": [{"HostIp": "0.0.0.0", "HostPort": "32768"}]},
        },
        "Config": {"ExposedPorts": {}},
    }
    assert extract_ports(running)[0].host_port == 32768
    stopped = {
        "Id": "deadbeefstopped1",
        "State": {"Status": "exited"},
        "HostConfig": {
            "NetworkMode": "bridge",
            "PortBindings": {"80/tcp": [{"HostIp": "0.0.0.0", "HostPort": "0"}]},
        },
        "NetworkSettings": {"Ports": None},
        "Config": {"ExposedPorts": {}},
    }
    recalled = extract_ports(stopped)
    assert recalled[0].host_port == 32768


def test_host_netns_joiner_gets_expose():
    vpn = ContainerInfo(
        name="vpn", status="running", image="vpn",
        network_mode="host", container_id="abc123def456",
    )
    helper = ContainerInfo(
        name="helper", status="running", image="helper",
        network_mode="container:vpn", container_id="fff111aaa222",
        ports=[],
    )
    _attach_host_netns_sockets(
        [vpn, helper],
        {"fff111aaa222": {"8080/tcp": {}}},
    )
    assert any(p.host_port == 8080 and p.source == "expose" for p in helper.ports)


def test_included_compose_yml_is_not_its_own_stack(tmp_path):
    shared = tmp_path / "shared"
    wiki = tmp_path / "wiki"
    blog = tmp_path / "blog"
    shared.mkdir()
    wiki.mkdir()
    blog.mkdir()
    (shared / "compose.yml").write_text(
        "services:\n  db:\n    ports:\n      - '5432:5432'\n",
        encoding="utf-8",
    )
    (wiki / "compose.yml").write_text(
        "include:\n  - ../shared/compose.yml\n",
        encoding="utf-8",
    )
    (blog / "compose.yml").write_text(
        "include:\n  - ../shared/compose.yml\n",
        encoding="utf-8",
    )
    ports = [p for p in scan_compose_files(str(tmp_path)) if p.port == 5432]
    assert {p.project_dir for p in ports} == {"wiki", "blog"}


def test_external_macvlan_static_ip(tmp_path):
    app = tmp_path / "cam"
    app.mkdir()
    (app / "compose.yml").write_text(
        "networks:\n  lan:\n    external: true\n"
        "services:\n  cam:\n    networks:\n      lan:\n        ipv4_address: 192.168.1.50\n"
        "    expose:\n      - '80'\n",
        encoding="utf-8",
    )
    lan = {(p.port, p.host_ip) for p in scan_compose_files(str(tmp_path))}
    assert (80, "192.168.1.50") in lan


def test_unraid_unmapped_webui_port_is_dropped():
    assert extract_label_urls(
        {"net.unraid.docker.webui": "http://[IP]:[PORT:8096]/"},
        ports=[PortMapping(host_port=18096, host_ip="0.0.0.0", container_port=80, protocol="tcp")],
    ) == []


def test_joiner_prefix_match_requires_unique_id():
    host = ContainerInfo(
        name="vpn", status="running", image="vpn",
        network_mode="host", container_id="aaaaaaaaaaaa1111",
    )
    other = ContainerInfo(
        name="web", status="running", image="web",
        network_mode="bridge", container_id="aaaaaaabbbbb2222",
    )
    by_name = {"vpn": host, "web": other}
    by_id = {
        host.container_id: host, host.container_id[:12]: host,
        other.container_id: other, other.container_id[:12]: other,
    }
    assert _resolve_container_ref("aaaa", by_name, by_id) is None
    assert _resolve_container_ref("aaaaaaaaaaaa", by_name, by_id) is host
    assert _resolve_container_ref("aaaaaaaaaaaa11", by_name, by_id) is host
    assert _resolve_container_ref("aaaaaaabbbbb", by_name, by_id) is other
    assert _network_is_host_netns("container:aaaaaaaaaaaa11", by_name, by_id) is True
    assert _network_is_host_netns("container:aaaaaaabbbbb", by_name, by_id) is False


def test_sibling_include_macvlan_is_visible(tmp_path):
    app = tmp_path / "cam"
    app.mkdir()
    (app / "networks.yml").write_text(
        "networks:\n  lan:\n    driver: macvlan\n",
        encoding="utf-8",
    )
    (app / "cam.yml").write_text(
        "services:\n  cam:\n    networks:\n      lan:\n        ipv4_address: 192.168.1.50\n"
        "    expose:\n      - '80'\n",
        encoding="utf-8",
    )
    (app / "compose.yml").write_text(
        "include:\n  - networks.yml\n  - cam.yml\n",
        encoding="utf-8",
    )
    lan = {(p.port, p.host_ip) for p in scan_compose_files(str(tmp_path))}
    assert (80, "192.168.1.50") in lan


def test_include_path_list_overlays(tmp_path):
    shared = tmp_path / "shared"
    app = tmp_path / "app"
    shared.mkdir()
    app.mkdir()
    (shared / "base.yml").write_text(
        "services:\n  db:\n    ports:\n      - '5432:5432'\n",
        encoding="utf-8",
    )
    (shared / "over.yml").write_text(
        "services:\n  db:\n    ports: !override\n      - '15432:5432'\n",
        encoding="utf-8",
    )
    (app / "compose.yml").write_text(
        "include:\n  - path:\n      - ../shared/base.yml\n      - ../shared/over.yml\n",
        encoding="utf-8",
    )
    ports = {p.port for p in scan_compose_files(str(tmp_path)) if p.port in (5432, 15432)}
    assert ports == {15432}


def test_include_skips_sibling_override(tmp_path):
    shared = tmp_path / "shared"
    app = tmp_path / "app"
    shared.mkdir()
    app.mkdir()
    (shared / "compose.yml").write_text(
        "services:\n  db:\n    ports:\n      - '5432:5432'\n",
        encoding="utf-8",
    )
    (shared / "compose.override.yml").write_text(
        "services:\n  db:\n    ports:\n      - '15432:5432'\n",
        encoding="utf-8",
    )
    (app / "compose.yml").write_text(
        "include:\n  - ../shared/compose.yml\n",
        encoding="utf-8",
    )
    ports = {p.port for p in scan_compose_files(str(tmp_path)) if p.port in (5432, 15432)}
    assert ports == {5432}


def test_network_mode_reset_drops_host_expose(tmp_path):
    app = tmp_path / "app"
    app.mkdir()
    (app / "compose.yml").write_text(
        "services:\n  web:\n    network_mode: host\n    expose:\n      - '80'\n"
        "    ports:\n      - '8080:80'\n",
        encoding="utf-8",
    )
    (app / "compose.override.yml").write_text(
        "services:\n  web:\n    network_mode: !reset\n    ports:\n      - '8080:80'\n",
        encoding="utf-8",
    )
    numbers = {p.port for p in scan_compose_files(str(app))}
    assert 8080 in numbers
    assert 80 not in numbers


def test_empty_hostip_records_dual_stack():
    attrs = {
        "HostConfig": {
            "NetworkMode": "bridge",
            "PortBindings": {"80/tcp": [{"HostIp": "", "HostPort": "50000"}]},
        },
        "NetworkSettings": {"Ports": {}},
        "Config": {"ExposedPorts": {}},
    }
    ips = {p.host_ip for p in extract_ports(attrs) if p.host_port == 50000}
    assert ips == {"0.0.0.0", "::"}


def test_stopped_mixed_publish_keeps_ephemeral():
    running = {
        "Id": "deadbeefmixed1",
        "State": {"Status": "running"},
        "HostConfig": {
            "NetworkMode": "bridge",
            "PortBindings": {
                "80/tcp": [{"HostIp": "0.0.0.0", "HostPort": "8080"}],
                "443/tcp": [{"HostIp": "0.0.0.0", "HostPort": "32768"}],
            },
        },
        "NetworkSettings": {
            "Ports": {
                "80/tcp": [{"HostIp": "0.0.0.0", "HostPort": "8080"}],
                "443/tcp": [{"HostIp": "0.0.0.0", "HostPort": "32768"}],
            },
        },
        "Config": {"ExposedPorts": {}},
    }
    assert {p.host_port for p in extract_ports(running)} == {8080, 32768}
    stopped = {
        "Id": "deadbeefmixed1",
        "State": {"Status": "exited"},
        "HostConfig": {
            "NetworkMode": "bridge",
            "PortBindings": {
                "80/tcp": [{"HostIp": "0.0.0.0", "HostPort": "8080"}],
                "443/tcp": [{"HostIp": "0.0.0.0", "HostPort": "0"}],
            },
        },
        "NetworkSettings": {"Ports": None},
        "Config": {"ExposedPorts": {}},
    }
    assert {p.host_port for p in extract_ports(stopped)} == {8080, 32768}


def test_homepage_template_href_is_dropped():
    assert extract_label_urls({"homepage.href": "http://{{hostname}}:2283"}) == []
    assert extract_label_urls({"wud.href": "{{href}}"}) == []
    assert "http://photos.lan:2283" in extract_label_urls(
        {"homepage.href": "http://photos.lan:2283"},
    )


def test_traefik_label_port_follows_host_router():
    labels = {
        "traefik.http.services.metrics.loadbalancer.server.port": "8082",
        "traefik.http.services.wiki.loadbalancer.server.port": "80",
        "traefik.http.routers.wiki.rule": "Host(`wiki.lan`)",
    }
    assert _traefik_service_port(labels) == 80


def test_stopped_macvlan_uses_ipam_config(monkeypatch):
    monkeypatch.setattr(
        "backend.docker_scanner._network_driver",
        lambda client, nid: "macvlan",
    )
    extra = _macvlan_ports(None, {
        "NetworkSettings": {"Networks": {"lan": {
            "NetworkID": "abc",
            "IPAddress": "",
            "IPAMConfig": {"IPv4Address": "192.168.1.50", "IPv6Address": "fd12::10"},
        }}},
        "Config": {"ExposedPorts": {"80/tcp": {}}},
    }, [])
    ips = {row.host_ip for row in extra}
    assert ips == {"192.168.1.50", "fd12::10"}


def test_last_publish_evicts_oldest(monkeypatch):
    import backend.docker_scanner as ds
    monkeypatch.setattr(ds, "_LAST_PUBLISH", {})
    monkeypatch.setattr(ds, "_LAST_PUBLISH_MAX", 2)
    _remember_publish("aaaa", [PortMapping(host_port=1, host_ip="0.0.0.0", container_port=None, protocol="tcp")])
    _remember_publish("bbbb", [PortMapping(host_port=2, host_ip="0.0.0.0", container_port=None, protocol="tcp")])
    _remember_publish("aaaa", [PortMapping(host_port=11, host_ip="0.0.0.0", container_port=None, protocol="tcp")])
    _remember_publish("cccc", [PortMapping(host_port=3, host_ip="0.0.0.0", container_port=None, protocol="tcp")])
    assert _recall_publish("bbbb") == []
    assert _recall_publish("aaaa")[0].host_port == 11
    assert _recall_publish("cccc")[0].host_port == 3


def test_extract_port_labels_parses_and_ignores_junk():
    from backend.docker_scanner import extract_port_labels

    labels = {
        "port-light.port.8080.name": "My App UI",
        "port-light.port.8080.category": "web",
        "port-light.port.53/udp.name": "bad key",
        "port-light.port.70000.name": "out of range",
        "port-light.port.9000.name": "   ",
        "com.docker.compose.project": "wiki",
    }
    out = extract_port_labels(labels)
    assert out == {8080: {"name": "My App UI", "category": "web"}}


def test_container_label_names_feed_known_service():
    from backend.classification import classify as _classify

    host = ContainerInfo(
        name="app", status="running", image="app", network_mode="bridge",
        ports=[PortMapping(host_port=8090, host_ip="0.0.0.0", container_port=80, protocol="tcp")],
        port_labels={80: {"name": "App UI", "category": "web"}},
    )
    out = _classify([], [host], [], [], hidden_ports=[],
                    range_start=1, range_end=65535,
                    include_hidden=False, hidden_locked=False)
    row = next(p for p in out["ports"] if p["port"] == 8090)
    assert row["known_service"]["name"] == "App UI"
    assert row["known_service"]["from_label"] is True
    # label keyed by host port also matches
    host2 = ContainerInfo(
        name="app2", status="running", image="app2", network_mode="bridge",
        ports=[PortMapping(host_port=8091, host_ip="0.0.0.0", container_port=80, protocol="tcp")],
        port_labels={8091: {"name": "Host Key"}},
    )
    out2 = _classify([], [host2], [], [], hidden_ports=[],
                     range_start=1, range_end=65535,
                     include_hidden=False, hidden_locked=False)
    row2 = next(p for p in out2["ports"] if p["port"] == 8091)
    assert row2["known_service"]["name"] == "Host Key"


def test_scan_with_ss_retries_past_help_flavored_variants(monkeypatch):
    """`-h` means help in iproute2: it exits 0 with usage text, which used to be
    mistaken for a legitimately empty listen table. The ladder must move on."""
    from types import SimpleNamespace

    from backend import port_scanner as ps

    usage = "Usage: ss [ OPTIONS ]\nss [ OPTIONS ] [ STATE FILTER ]\n"
    sample = 'tcp   LISTEN 0  4096  0.0.0.0:6379  0.0.0.0:*  users:(("redis",pid=9,fd=8))'
    calls: list[list[str]] = []

    def fake_run(args, capture_output, text, timeout):
        calls.append(list(args))
        if any(a.startswith("-") and "h" in a[1:] for a in args[1:]):
            return SimpleNamespace(returncode=0, stdout=usage, stderr="")
        return SimpleNamespace(returncode=0, stdout=sample, stderr="")

    monkeypatch.setattr(ps.subprocess, "run", fake_run)
    ports = ps._scan_with_ss()
    assert [p.port for p in ports] == [6379]
    assert calls, "no ss variants were tried"
    assert all("-h" not in args[1:] for args in calls), "help flag still in the ladder"


def test_parse_lsof_line_variants():
    header = "COMMAND   PID  USER   FD   TYPE             DEVICE SIZE/OFF NODE NAME"
    assert parse_lsof_line(header) is None
    assert parse_lsof_line("") is None

    v4 = parse_lsof_line(
        "rapportd  912 exampleuser   10u  IPv4 0xabc      0t0  TCP *:49152 (LISTEN)"
    )
    assert v4 == ListeningPort(port=49152, protocol="tcp", ip="0.0.0.0",
                               process_name="rapportd", pid=912)

    loop = parse_lsof_line(
        "Python  40905 exampleuser   12u  IPv4 0xdef      0t0  TCP 127.0.0.1:2100 (LISTEN)"
    )
    assert loop and loop.ip == "127.0.0.1" and loop.port == 2100

    v6 = parse_lsof_line(
        "caddy  777 root    6u  IPv6 0x111      0t0  TCP [fe80::1]:443 (LISTEN)"
    )
    assert v6 and v6.protocol == "tcp6" and v6.ip == "fe80::1" and v6.port == 443

    udp = parse_lsof_line(
        "mDNSRespo  401 exampleuser   20u  IPv4 0x222      0t0  UDP *:5353"
    )
    assert udp and udp.protocol == "udp" and udp.port == 5353

    assert parse_lsof_line("garbage line without columns") is None
    bad_port = parse_lsof_line(
        "x  1 u 4u IPv4 0x0 0t0 TCP *:99999"
    )
    assert bad_port is None

    # command paths keep the basename only
    sub = parse_lsof_line(
        "/usr/sbin/caddy  777 root    6u  IPv4 0x333      0t0  TCP *:443 (LISTEN)"
    )
    assert sub and sub.process_name == "caddy"


def test_listen_scan_source_lsof_on_macos(monkeypatch):
    import sys

    from backend import port_scanner as ps

    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(ps.shutil, "which", lambda name: "/usr/sbin/lsof" if name == "lsof" else None)
    monkeypatch.setattr(ps.os.path, "exists", lambda path: False)
    assert listen_scan_source() == "lsof"
    assert ps.host_listen_trusted() is True


@pytest.mark.parametrize('entry', ['20000-20255:30000-30255', {'published': '20000-20255', 'target': 80}])
def test_large_port_ranges_are_complete(entry):
    rows = parse_port_entry(entry)
    assert len(rows) == 256
    assert [r['host_port'] for r in rows] == list(range(20000, 20256))
    if isinstance(entry, str):
        assert rows[-1]['container_port'] == 30255


def test_scan_expansion_budget_includes_all_files(tmp_path, monkeypatch):
    import backend.compose_scanner as scanner
    monkeypatch.setattr(scanner, '_MAX_SCAN_PORTS', 300)
    for name in ['a', 'b']:
        folder = tmp_path / name
        folder.mkdir()
        (folder / 'compose.yaml').write_text('services:\n  demo:\n    ports: ["20000-20255:80"]\n')
    scan = scan_compose_tree(str(tmp_path))
    assert scan.incomplete
    assert len(scan.ports) <= 300
    assert scan.diagnostics[-1]['code'] == 'port_budget'
    assert scan.diagnostics[-1]['limit'] == 300


def test_large_range_boundaries_and_scan_budget_reset(tmp_path, monkeypatch):
    import backend.compose_scanner as scanner
    assert len(expand_port_range('61440-65535')) == 4096
    rows = parse_expose_entry('20000-20255/udp')
    assert len(rows) == 256 and rows[-1]['container_port'] == 20255
    with pytest.raises(ComposeWouldFail):
        parse_short_port('20000-20255:30000-30001')
    target = tmp_path / 'compose.yaml'
    target.write_text('services:\n  demo:\n    ports: ["20000-20255:80"]\n')
    monkeypatch.setattr(scanner, '_MAX_SCAN_PORTS', 255)
    assert scan_compose_tree(str(tmp_path)).incomplete
    monkeypatch.setattr(scanner, '_MAX_SCAN_PORTS', 256)
    assert len(scan_compose_tree(str(tmp_path)).ports) == 256
    assert len(scan_compose_tree(str(tmp_path)).ports) == 256


def test_parse_lsof_line_rejects_connected_outbound_sockets():
    assert parse_lsof_line(
        "curl  1200 operator   5u  IPv4 0x10      0t0  UDP 192.0.2.10:55123->198.51.100.20:443"
    ) is None
    assert parse_lsof_line(
        "quic  1201 operator   6u  IPv6 0x11      0t0  UDP [2001:db8::10]:55123->[2001:db8::20]:443"
    ) is None
    assert parse_lsof_line(
        "ssh   1202 operator   7u  IPv4 0x12      0t0  TCP 192.0.2.10:55123->198.51.100.20:22 (ESTABLISHED)"
    ) is None
    local_v4 = parse_lsof_line(
        "dnsd  1203 operator   8u  IPv4 0x13      0t0  UDP 192.0.2.10:5353"
    )
    assert local_v4 == ListeningPort(
        port=5353, protocol="udp", ip="192.0.2.10", process_name="dnsd", pid=1203,
    )
    local_v6 = parse_lsof_line(
        "dnsd  1204 operator   9u  IPv6 0x14      0t0  UDP [2001:db8::10]:5353"
    )
    assert local_v6 == ListeningPort(
        port=5353, protocol="udp6", ip="2001:db8::10", process_name="dnsd", pid=1204,
    )


def test_compose_symlinks_to_regular_files_and_shared_templates(tmp_path):
    templates = tmp_path / "templates"
    scan_root = tmp_path / "stacks"
    prod = scan_root / "prod"
    staging = scan_root / "staging"
    for d in (templates, prod, staging):
        d.mkdir(parents=True)
    shared_compose = templates / "service.yml"
    shared_compose.write_text(
        "services:\n  web:\n    ports:\n      - '${HTTP_PORT}:80'\n",
        encoding="utf-8",
    )
    prod_env = templates / "prod.env"
    prod_env.write_text("HTTP_PORT=18080\n", encoding="utf-8")
    os.symlink(shared_compose, prod / "compose.yml")
    os.symlink(prod_env, prod / ".env")
    os.symlink(shared_compose, staging / "compose.yml")
    (staging / ".env").write_text("HTTP_PORT=18081\n", encoding="utf-8")

    scan = scan_compose_tree(str(scan_root))
    assert scan.incomplete is False
    found = {(p.project_dir, p.port) for p in scan.ports}
    assert found == {("prod", 18080), ("staging", 18081)}


def test_compose_rejects_fifos_sensitive_trees_and_oversized_inputs(tmp_path, monkeypatch):
    data_dir = tmp_path / "store"
    data_dir.mkdir()
    secret_store = data_dir / "port_light.json"
    secret_store.write_text('{"manual_ports": [{"port": 9999}]}', encoding="utf-8")
    monkeypatch.setenv("PORT_LIGHT_DATA_DIR", str(data_dir))

    scan_root = tmp_path / "compose"
    good = scan_root / "good"
    good.mkdir(parents=True)
    (good / "compose.yml").write_text(
        "services:\n  ok:\n    ports: ['18100:80']\n",
        encoding="utf-8",
    )

    data_link = scan_root / "data-link"
    data_link.mkdir()
    os.symlink(secret_store, data_link / "compose.yml")

    dev_link = scan_root / "dev-link"
    dev_link.mkdir()
    os.symlink("/dev/null", dev_link / "compose.yml")

    env_leak = scan_root / "env-leak"
    env_leak.mkdir()
    os.symlink(secret_store, env_leak / "stolen.env")
    (env_leak / "compose.yml").write_text(
        "env_file:\n  - path: stolen.env\n    required: false\n"
        "services:\n  s:\n    ports: ['18101:80']\n",
        encoding="utf-8",
    )

    big_yaml = scan_root / "big-yaml"
    big_yaml.mkdir()
    (big_yaml / "compose.yml").write_text(
        "services:\n  s:\n    ports: ['18102:80']\n#" + ("x" * (2 * 1024 * 1024 + 64)),
        encoding="utf-8",
    )

    big_env = scan_root / "big-env"
    big_env.mkdir()
    (big_env / ".env").write_text(
        "P=18103\n#" + ("y" * (512 * 1024 + 64)),
        encoding="utf-8",
    )
    (big_env / "compose.yml").write_text(
        "services:\n  s:\n    ports: ['${P}:80']\n",
        encoding="utf-8",
    )

    if hasattr(os, "mkfifo"):
        fifo_dir = scan_root / "fifo-stack"
        fifo_dir.mkdir()
        try:
            os.mkfifo(fifo_dir / "compose.yml")
        except OSError:
            pass

    scan = scan_compose_tree(str(scan_root))
    assert scan.incomplete is True
    assert {p.port for p in scan.ports} == {18100}


def test_compose_yaml_anchor_bomb_aborts_before_materialization(tmp_path):
    bomb = tmp_path / "bomb"
    ok = tmp_path / "ok"
    bomb.mkdir()
    ok.mkdir()
    lines = ["x-l0: &l0 [1, 2, 3, 4, 5, 6, 7, 8, 9, 10]"]
    for idx in range(1, 7):
        prev = f"*l{idx - 1}"
        lines.append(f"x-l{idx}: &l{idx} [{', '.join([prev] * 10)}]")
    lines.append("services:\n  web:\n    ports: ['18200:80']\n")
    payload = "\n".join(lines)
    assert len(payload.encode("utf-8")) < 5 * 1024
    (bomb / "compose.yml").write_text(payload, encoding="utf-8")
    (ok / "compose.yml").write_text(
        "services:\n  web:\n    ports: ['18201:80']\n",
        encoding="utf-8",
    )
    scan = scan_compose_tree(str(tmp_path))
    assert scan.incomplete is True
    assert {p.port for p in scan.ports} == {18201}


def test_degradation_scope_never_leaks_interpolated_env_secrets(tmp_path):
    from backend import degradations

    secret = "s3cr3t-token-value-9f8e7d"
    for idx, body in enumerate((
        "env_file: ${TOKEN}.env\nservices:\n  w:\n    ports: ['8080:80']\n",
        "include:\n  - ${TOKEN}.yml\nservices: {}\n",
        "services:\n  w:\n    extends:\n      file: ${TOKEN}.yml\n      service: base\n",
        "services:\n  w:\n    ports: ['${MISSING_REQ:?${TOKEN}}:80']\n",
    )):
        sub = tmp_path / f"case{idx}"
        sub.mkdir()
        (sub / ".env").write_text(f"TOKEN={secret}\n", encoding="utf-8")
        (sub / "compose.yml").write_text(body, encoding="utf-8")

    degradations.reset()
    try:
        scan = scan_compose_tree(str(tmp_path))
        assert scan.incomplete is True
        events = degradations.recent(20)
        assert events
        for event in events:
            assert secret not in event["scope"]
            assert secret not in event["reason"]
        for diag in scan.diagnostics:
            assert secret not in str(diag)
    finally:
        degradations.reset()


def test_override_with_extends_preserves_reset_and_override_tags(tmp_path):
    common = tmp_path / "common.yml"
    common.write_text(
        "services:\n"
        "  base:\n"
        "    ports:\n"
        "      - '8080:80'\n"
        "      - '8081:81'\n"
        "    deploy:\n"
        "      ports:\n"
        "        - published: 8082\n"
        "          target: 82\n"
        "  hostbase:\n"
        "    network_mode: host\n"
        "    expose:\n"
        "      - '5353/udp'\n",
        encoding="utf-8",
    )

    reset_app = tmp_path / "reset-app"
    reset_app.mkdir()
    (reset_app / "compose.yml").write_text(
        "services:\n"
        "  web:\n"
        "    extends:\n"
        "      file: ../common.yml\n"
        "      service: base\n"
        "    ports:\n"
        "      - '8443:443'\n"
        "  dns:\n"
        "    extends:\n"
        "      file: ../common.yml\n"
        "      service: hostbase\n",
        encoding="utf-8",
    )
    (reset_app / "compose.override.yml").write_text(
        "services:\n"
        "  web:\n"
        "    ports: !reset\n"
        "      - '9090:80'\n"
        "    deploy:\n"
        "      ports: !override\n"
        "        - published: 9091\n"
        "          target: 82\n"
        "  dns:\n"
        "    network_mode: !reset\n"
        "    ports:\n"
        "      - '15353:5353/udp'\n",
        encoding="utf-8",
    )
    ports = scan_compose_files(str(tmp_path))
    by_svc: dict[str, set[int]] = {}
    for row in ports:
        by_svc.setdefault(row.service_name, set()).add(row.port)
    assert by_svc["web"] == {9090, 9091}
    assert by_svc["dns"] == {15353}

    layered = tmp_path / "layered"
    layered.mkdir()
    (layered / "compose.yml").write_text(
        "services:\n"
        "  web:\n"
        "    extends:\n"
        "      file: ../common.yml\n"
        "      service: base\n"
        "    ports: !reset\n"
        "      - '8443:443'\n",
        encoding="utf-8",
    )
    (layered / "compose.override.yml").write_text(
        "services:\n"
        "  web:\n"
        "    ports:\n"
        "      - '9443:8443'\n",
        encoding="utf-8",
    )
    layered_ports = {
        p.port for p in scan_compose_files(str(tmp_path))
        if p.project_dir == "layered" and p.service_name == "web"
    }
    assert layered_ports == {8082, 8443, 9443}


def test_override_overlays_extends_and_env_file_and_multihop_extends_env(tmp_path):
    tier_c = tmp_path / "tier-c"
    tier_b = tmp_path / "tier-b"
    tier_a = tmp_path / "tier-a"
    for d in (tier_c, tier_b, tier_a):
        d.mkdir()
    (tier_c / ".env").write_text("C_PORT=17001\nB_PORT=16999\n", encoding="utf-8")
    (tier_c / "base.yml").write_text(
        "services:\n"
        "  core:\n"
        "    ports:\n"
        "      - '${B_PORT}:80'\n"
        "      - '${C_PORT}:81'\n"
        "      - '${B_EXTRA}:82'\n",
        encoding="utf-8",
    )
    (tier_b / ".env").write_text("B_PORT=17002\n", encoding="utf-8")
    (tier_b / "extra.env").write_text("B_EXTRA=17003\n", encoding="utf-8")
    (tier_b / "mid.yml").write_text(
        "env_file: extra.env\n"
        "services:\n"
        "  mid:\n"
        "    extends:\n"
        "      file: ../tier-c/base.yml\n"
        "      service: core\n",
        encoding="utf-8",
    )
    (tier_a / "compose.yml").write_text(
        "services:\n"
        "  app:\n"
        "    image: example.invalid/app:latest\n",
        encoding="utf-8",
    )
    (tier_a / "compose.override.yml").write_text(
        "services:\n"
        "  app:\n"
        "    extends:\n"
        "      file: ../tier-b/mid.yml\n"
        "      service: mid\n"
        "    ports:\n"
        "      - '17004:83'\n",
        encoding="utf-8",
    )
    assert {p.port for p in scan_compose_files(str(tmp_path))} == {17001, 17002, 17003, 17004}

    broken = tmp_path / "broken-override-env"
    broken.mkdir()
    (broken / "compose.yml").write_text(
        "services:\n  app:\n    ports: ['17100:80']\n",
        encoding="utf-8",
    )
    (broken / "compose.override.yml").write_text(
        "services:\n  app:\n    env_file: missing-from-override.env\n",
        encoding="utf-8",
    )
    assert scan_compose_tree(str(broken)).incomplete is True


def test_compose_subdir_under_data_dir_reads_stacks_while_blocking_private_state(tmp_path, monkeypatch):
    monkeypatch.setenv("PORT_LIGHT_DATA_DIR", str(tmp_path))
    compose_dir = tmp_path / "compose"
    monkeypatch.setenv("COMPOSE_SCAN_DIR", str(compose_dir))

    (tmp_path / "port_light.json").write_text('{"manual_ports": []}', encoding="utf-8")
    (tmp_path / "analysis").mkdir()
    (tmp_path / "analysis" / "byok.json").write_text("SECRET_PORT=19999\n", encoding="utf-8")

    stack = compose_dir / "demo"
    stack.mkdir(parents=True)
    (stack / "compose.yaml").write_text(
        "services:\n  web:\n    ports: ['18090:80']\n",
        encoding="utf-8",
    )
    ok_scan = scan_compose_tree(str(compose_dir))
    assert ok_scan.incomplete is False
    assert [p.port for p in ok_scan.ports] == [18090]

    escape = compose_dir / "escape"
    escape.mkdir()
    (escape / "compose.yaml").write_text(
        "env_file:\n  - ../../analysis/byok.json\n"
        "services:\n  leak:\n    ports: ['${SECRET_PORT:-18091}:80']\n",
        encoding="utf-8",
    )
    escaped_scan = scan_compose_tree(str(compose_dir))
    assert escaped_scan.incomplete is True
    assert 19999 not in {p.port for p in escaped_scan.ports}


def test_compose_confines_include_env_file_project_dir_and_extends_to_scan_dir(tmp_path):
    from backend import degradations

    outside = tmp_path / "outside"
    stacks = tmp_path / "stacks"
    outside.mkdir()
    stacks.mkdir()
    (outside / "secret.env").write_text("SECRET=leaked-val\nPORT=19001\n", encoding="utf-8")
    (outside / ".env").write_text("PORT=19003\n", encoding="utf-8")
    (outside / "inc.yml").write_text(
        "services:\n  inc:\n    ports: ['19002:80']\n", encoding="utf-8",
    )
    (outside / "ext.yml").write_text(
        "services:\n  base:\n    ports: ['19004:80']\n", encoding="utf-8",
    )

    good = stacks / "good"
    good.mkdir()
    (good / "compose.yml").write_text(
        "services:\n  ok:\n    ports: ['18999:80']\n", encoding="utf-8",
    )

    case_env = stacks / "case-env"
    case_env.mkdir()
    (case_env / "compose.yml").write_text(
        "name: '${SECRET:-safe}'\n"
        "env_file:\n  - path: ../../outside/secret.env\n    required: false\n"
        "services:\n  s:\n    ports: ['${PORT:-18901}:80']\n",
        encoding="utf-8",
    )

    case_inc = stacks / "case-inc"
    case_inc.mkdir()
    (case_inc / "compose.yml").write_text(
        "include:\n  - ../../outside/inc.yml\n", encoding="utf-8",
    )

    case_glob = stacks / "case-glob"
    case_glob.mkdir()
    (case_glob / "compose.yml").write_text(
        "include:\n  - ../../outside/*.yml\n", encoding="utf-8",
    )

    case_proj = stacks / "case-proj"
    case_proj.mkdir()
    (case_proj / "local.yml").write_text(
        "services:\n  p:\n    ports: ['${PORT:-18903}:80']\n", encoding="utf-8",
    )
    (case_proj / "compose.yml").write_text(
        "include:\n  - path: local.yml\n    project_directory: ../../outside\n",
        encoding="utf-8",
    )

    case_ext = stacks / "case-ext"
    case_ext.mkdir()
    (case_ext / "compose.yml").write_text(
        "services:\n  web:\n    extends:\n      file: ../../outside/ext.yml\n      service: base\n",
        encoding="utf-8",
    )

    case_sym = stacks / "case-sym"
    case_sym.mkdir()
    os.symlink(outside / "secret.env", case_sym / "linked.env")
    (case_sym / "compose.yml").write_text(
        "env_file: linked.env\n"
        "services:\n  s:\n    ports: ['${PORT:-18905}:80']\n",
        encoding="utf-8",
    )

    degradations.reset()
    try:
        scan = scan_compose_tree(str(stacks))
        assert scan.incomplete is True
        assert {p.port for p in scan.ports} == {18999}
        assert all("leaked-val" not in (p.project_name or "") for p in scan.ports)
        assert degradations.recent(20)
    finally:
        degradations.reset()


def test_compose_include_glob_respects_max_files_budget(tmp_path):
    good = tmp_path / "good"
    huge = tmp_path / "huge"
    sub = huge / "sub"
    good.mkdir()
    sub.mkdir(parents=True)
    (good / "compose.yml").write_text(
        "services:\n  ok:\n    ports: ['8000:80']\n", encoding="utf-8",
    )
    for idx in range(5):
        (sub / f"f{idx}.yml").write_text(
            f"services:\n  s{idx}:\n    ports: ['{8100 + idx}:80']\n", encoding="utf-8",
        )
    (huge / "compose.yml").write_text(
        "include:\n  - sub/*.yml\n", encoding="utf-8",
    )

    capped = scan_compose_tree(str(tmp_path), max_files=4)
    assert capped.truncated is True
    assert capped.incomplete is True
    assert {p.port for p in capped.ports} == {8000}

    full = scan_compose_tree(str(tmp_path), max_files=10)
    assert full.truncated is False
    assert full.incomplete is False
    assert {p.port for p in full.ports} == {8000, 8100, 8101, 8102, 8103, 8104}


def test_substitute_vars_linear_time_and_output_cap():
    unclosed = "${" * 10_000
    assert substitute_vars(unclosed, {}) == unclosed
    assert substitute_vars("${unclosed ${OK:-42}", {}) == "${unclosed 42"
    assert substitute_vars("$a" * 5_000, {"a": "1"}) == "1" * 5_000

    with pytest.raises(ComposeWouldFail):
        substitute_vars("${BIG}" * 10, {"BIG": "x" * 100}, max_output=500)

    nested = "${A:-" * 40 + "1" + "}" * 40
    with pytest.raises(ComposeWouldFail):
        substitute_vars(nested, {})


def test_compose_multidoc_yaml_enforces_cumulative_node_budget(tmp_path, monkeypatch):
    from backend import compose_documents

    monkeypatch.setattr(compose_documents, "MAX_YAML_NODES", 100)
    doc = "x-pad: [" + ", ".join(str(i) for i in range(25)) + "]\n"
    payload = "---\n".join([doc] * 5) + "\nservices:\n  web:\n    ports: ['18300:80']\n"
    app = tmp_path / "multi"
    app.mkdir()
    (app / "compose.yml").write_text(payload, encoding="utf-8")

    scan = scan_compose_tree(str(tmp_path))
    assert scan.incomplete is True
    assert scan.ports == []


def test_safe_io_read_regular_bytes_uses_o_nofollow_and_blocks_race(tmp_path, monkeypatch):
    import errno
    from backend import safe_io

    real_file = tmp_path / "real.env"
    real_file.write_text("PORT=8080\n", encoding="utf-8")
    link_file = tmp_path / "link.env"
    os.symlink(real_file, link_file)

    seen_opens: list[tuple[str, int]] = []
    real_open = os.open

    def recording_open(path, flags, *args, **kwargs):
        seen_opens.append((os.fspath(path), flags))
        return real_open(path, flags, *args, **kwargs)

    monkeypatch.setattr(safe_io.os, "open", recording_open)
    assert safe_io.read_regular_bytes(link_file, max_bytes=1024) == b"PORT=8080\n"
    assert len(seen_opens) == 1
    opened_path, opened_flags = seen_opens[0]
    assert opened_path == os.path.realpath(real_file)
    if hasattr(os, "O_NOFOLLOW"):
        assert opened_flags & os.O_NOFOLLOW

        monkeypatch.setattr(safe_io.os, "open", real_open)
        real_realpath = os.path.realpath

        def raced_realpath(p):
            if os.fspath(p) == str(real_file):
                return str(link_file)
            return real_realpath(p)

        monkeypatch.setattr(safe_io.os.path, "realpath", raced_realpath)
        with pytest.raises(OSError) as caught:
            safe_io.read_regular_bytes(real_file, max_bytes=1024)
        assert caught.value.errno == errno.ELOOP


def test_proc_helpers_never_fallback_to_container_proc_when_host_proc_exists(monkeypatch):
    from backend import port_scanner as ps

    listed: list[str] = []

    def fake_listdir(path):
        listed.append(path)
        raise PermissionError("host pid unreadable")

    monkeypatch.setattr(ps.os.path, "exists", lambda p: p == "/host/proc")
    monkeypatch.setattr(ps.os, "listdir", fake_listdir)
    assert ps.socket_inodes_for_pid(42) == set()
    assert ps._read_children(42, "/host/proc") == []
    assert listed == ["/host/proc/42/fd", "/host/proc/42/task"]

    listed.clear()
    monkeypatch.setattr(ps.os.path, "exists", lambda _p: False)
    assert ps.socket_inodes_for_pid(42) == set()
    assert ps._read_children(42, "/host/proc") == []
    assert listed == ["/proc/42/fd", "/proc/42/task"]


def test_scan_listening_ports_follows_source_priority_without_spurious_ss_degradation(monkeypatch):
    import sys
    from backend import degradations, port_scanner as ps

    degradations.reset()
    try:
        def forbid_ss():
            raise AssertionError("ss must not be called")

        monkeypatch.setattr(ps, "_scan_with_ss", forbid_ss)

        monkeypatch.setattr(sys, "platform", "darwin")
        monkeypatch.setattr(ps.os.path, "exists", lambda _p: False)
        monkeypatch.setattr(ps.shutil, "which", lambda name: "/usr/sbin/lsof" if name == "lsof" else None)
        expected_mac = [ListeningPort(port=3000, protocol="tcp", ip="127.0.0.1")]
        monkeypatch.setattr(ps, "_scan_with_lsof", lambda: expected_mac)
        assert ps.scan_listening_ports() == expected_mac
        assert degradations.recent(20) == []

        monkeypatch.setattr(sys, "platform", "linux")
        monkeypatch.setattr(ps.os.path, "exists", lambda p: p == "/proc/net/tcp")
        monkeypatch.setattr(ps.shutil, "which", lambda _name: None)
        expected_proc = [ListeningPort(port=22, protocol="tcp", ip="0.0.0.0")]
        monkeypatch.setattr(ps, "_scan_with_proc", lambda prefer_pids=None: expected_proc)
        assert ps.scan_listening_ports() == expected_proc
        assert degradations.recent(20) == []
    finally:
        degradations.reset()


def test_attach_host_netns_sockets_traverses_descendant_pids_once(tmp_path, monkeypatch):
    from backend import docker_scanner as ds, port_scanner as ps

    def _add_proc(pid: int, children: list[int], inodes: list[int]) -> None:
        task_dir = tmp_path / str(pid) / "task" / str(pid)
        fd_dir = tmp_path / str(pid) / "fd"
        task_dir.mkdir(parents=True)
        fd_dir.mkdir(parents=True)
        (task_dir / "children").write_text(" ".join(str(c) for c in children), encoding="utf-8")
        for idx, ino in enumerate(inodes, start=3):
            os.symlink(f"socket:[{ino}]", fd_dir / str(idx))

    _add_proc(100, [101, 102], [10])
    _add_proc(101, [], [20, 30])
    _add_proc(102, [], [40])
    _add_proc(200, [201], [50])
    _add_proc(201, [], [60])

    real_desc = ps.descendant_pids
    real_inodes = ps.socket_inodes_for_pid
    desc_calls: list[int] = []

    def counting_desc(pid: int, proc_root: str = "/host/proc", max_pids: int = 256) -> list[int]:
        desc_calls.append(pid)
        return real_desc(pid, proc_root=str(tmp_path), max_pids=max_pids)

    def redirected_inodes(pid: int, proc_root: str = "/host/proc") -> set[int]:
        return real_inodes(pid, proc_root=str(tmp_path))

    monkeypatch.setattr(ps, "descendant_pids", counting_desc)
    monkeypatch.setattr(ds, "descendant_pids", counting_desc)
    monkeypatch.setattr(ps, "socket_inodes_for_pid", redirected_inodes)
    monkeypatch.setattr(ds, "socket_inodes_for_pid", redirected_inodes, raising=False)

    host_running = ContainerInfo(
        name="hostapp", status="running", image="app",
        network_mode="host", pid=100, container_id="host111111111111",
    )
    host_stopped = ContainerInfo(
        name="hoststopped", status="exited", image="app",
        network_mode="host", pid=None, container_id="host222222222222",
    )
    joiner = ContainerInfo(
        name="sidecar", status="running", image="sidecar",
        network_mode="container:hostapp", pid=200, container_id="join333333333333",
    )

    _attach_host_netns_sockets([host_running, host_stopped, joiner])

    assert desc_calls == [100, 200]
    assert host_running.pids == {100, 101, 102}
    assert host_running.socket_inodes == {10, 20, 30, 40}
    assert host_stopped.pids == set()
    assert host_stopped.socket_inodes == set()
    assert joiner.pids == {200, 201}
    assert joiner.socket_inodes == {50, 60}


def _make_docker_fixtures():
    def _summary(
        cid: str,
        name: str,
        *,
        state: str = "running",
        status_text: str = "Up 2 minutes",
        created: int = 1700000000,
        ports: list[dict] | None = None,
        network_mode: str = "bridge",
        networks: dict | None = None,
        labels: dict | None = None,
    ) -> dict:
        return {
            "Id": cid,
            "Names": [f"/{name.lstrip('/')}"],
            "State": state,
            "Status": status_text,
            "Created": created,
            "Ports": [] if ports is None else ports,
            "HostConfig": {"NetworkMode": network_mode},
            "NetworkSettings": {"Networks": {} if networks is None else networks},
            "Labels": {} if labels is None else labels,
        }

    def _attrs(
        cid: str,
        name: str,
        *,
        status: str = "running",
        pid: int = 0,
        image: str = "nginx:alpine",
        network_mode: str = "bridge",
        port_bindings: dict | None = None,
        net_ports: dict | None = None,
        networks: dict | None = None,
        exposed: dict | None = None,
        labels: dict | None = None,
        env: list[str] | None = None,
    ) -> dict:
        return {
            "Id": cid,
            "Name": f"/{name.lstrip('/')}",
            "State": {"Status": status, "Pid": pid},
            "Config": {
                "Image": image,
                "Labels": {} if labels is None else labels,
                "ExposedPorts": {} if exposed is None else exposed,
                "Env": [] if env is None else env,
            },
            "HostConfig": {
                "NetworkMode": network_mode,
                "PortBindings": {} if port_bindings is None else port_bindings,
            },
            "NetworkSettings": {
                "Ports": {} if net_ports is None else net_ports,
                "Networks": {} if networks is None else networks,
            },
        }

    return _summary, _attrs


def test_scan_containers_caches_unchanged_bridge_and_stopped_containers(monkeypatch):
    from docker.models.containers import ContainerCollection
    from backend import docker_scanner as ds

    make_summary, make_attrs = _make_docker_fixtures()
    cid_run = "run111111111111222222222222"
    cid_stop = "stp111111111111222222222222"

    summaries_state = [
        make_summary(
            cid_run, "web", state="running", status_text="Up 2 minutes",
            ports=[
                {"IP": "0.0.0.0", "PrivatePort": 80, "PublicPort": 8080, "Type": "tcp"},
                {"PrivatePort": 443, "Type": "tcp"},
            ],
            labels={"traefik.http.routers.web.rule": "Host(`web.home.arpa`)"},
        ),
        make_summary(
            cid_stop, "worker", state="exited", status_text="Exited (0) 5 minutes ago",
            ports=[],
        ),
    ]
    attrs_by_id = {
        cid_run: make_attrs(
            cid_run, "web", status="running", pid=4100,
            port_bindings={"80/tcp": [{"HostIp": "0.0.0.0", "HostPort": "8080"}]},
            net_ports={"80/tcp": [{"HostIp": "0.0.0.0", "HostPort": "8080"}]},
            labels={"traefik.http.routers.web.rule": "Host(`web.home.arpa`)"},
        ),
        cid_stop: make_attrs(
            cid_stop, "worker", status="exited", pid=0,
            port_bindings={"9000/tcp": [{"HostIp": "0.0.0.0", "HostPort": "9000"}]},
        ),
    }

    class FakeLowLevelApi:
        def __init__(self):
            self.list_calls = 0
            self.inspect_calls: list[str] = []

        def containers(self, **_kwargs):
            self.list_calls += 1
            return list(summaries_state)

        def inspect_container(self, cid):
            self.inspect_calls.append(cid)
            return attrs_by_id[cid]

    class FakeClient:
        def __init__(self):
            self.api = FakeLowLevelApi()
            self.containers = ContainerCollection(client=self)

    client = FakeClient()
    monkeypatch.setattr(ds, "_INSPECT_CACHE", {}, raising=False)
    monkeypatch.setattr(ds, "_LAST_PUBLISH", {})
    monkeypatch.setattr(ds, "_docker_client", lambda: client)

    first = ds.scan_containers()
    assert client.api.list_calls == 1
    assert client.api.inspect_calls == [cid_run, cid_stop]
    assert [(c.name, c.status) for c in first] == [("web", "running"), ("worker", "exited")]
    assert first[0].urls == ["https://web.home.arpa"]

    # Relative human-readable Status ticking forward must NOT invalidate the cache.
    summaries_state[0] = {**summaries_state[0], "Status": "Up 3 minutes"}
    summaries_state[1] = {**summaries_state[1], "Status": "Exited (0) 6 minutes ago"}

    second = ds.scan_containers()
    assert client.api.list_calls == 2
    assert client.api.inspect_calls == [cid_run, cid_stop]
    assert second == first


def test_scan_containers_cache_invalidates_on_state_port_rename_macvlan_and_recreate(monkeypatch):
    from types import SimpleNamespace
    from docker.models.containers import ContainerCollection
    from backend import docker_scanner as ds

    make_summary, make_attrs = _make_docker_fixtures()
    cid = "app111111111111222222222222"
    current_summary = make_summary(
        cid, "web", state="running",
        ports=[{"IP": "0.0.0.0", "PrivatePort": 80, "PublicPort": 32768, "Type": "tcp"}],
        networks={"lan": {"NetworkID": "net-lan", "IPAddress": "192.168.1.50", "GlobalIPv6Address": ""}},
    )
    current_attrs = make_attrs(
        cid, "web", status="running", pid=500,
        port_bindings={"80/tcp": [{"HostIp": "0.0.0.0", "HostPort": ""}]},
        net_ports={"80/tcp": [{"HostIp": "0.0.0.0", "HostPort": "32768"}]},
        networks={"lan": {"NetworkID": "net-lan", "IPAddress": "192.168.1.50", "GlobalIPv6Address": ""}},
        exposed={"80/tcp": {}},
    )

    class FakeLowLevelApi:
        def __init__(self):
            self.inspect_calls: list[str] = []

        def containers(self, **_kwargs):
            return [current_summary]

        def inspect_container(self, target_cid):
            self.inspect_calls.append(target_cid)
            return current_attrs

    class FakeNetworks:
        def get(self, _net_id):
            return SimpleNamespace(attrs={"Driver": "macvlan"})

    class FakeClient:
        def __init__(self):
            self.api = FakeLowLevelApi()
            self.containers = ContainerCollection(client=self)
            self.networks = FakeNetworks()

    client = FakeClient()
    monkeypatch.setattr(ds, "_INSPECT_CACHE", {}, raising=False)
    monkeypatch.setattr(ds, "_LAST_PUBLISH", {})
    monkeypatch.setattr(ds, "_NET_DRIVER", {})
    monkeypatch.setattr(ds, "_docker_client", lambda: client)

    scan1 = ds.scan_containers()
    assert len(client.api.inspect_calls) == 1
    assert any(p.host_port == 32768 and p.source == "publish" for p in scan1[0].ports)
    assert any(p.host_ip == "192.168.1.50" and p.source == "macvlan" for p in scan1[0].ports)

    # 1. State transition running -> exited must re-inspect and recall ephemeral port.
    current_summary = make_summary(
        cid, "web", state="exited", ports=[],
        networks={"lan": {"NetworkID": "net-lan", "IPAddress": "", "GlobalIPv6Address": ""}},
    )
    current_attrs = make_attrs(
        cid, "web", status="exited", pid=0,
        port_bindings={"80/tcp": [{"HostIp": "0.0.0.0", "HostPort": ""}]},
        net_ports={},
        networks={"lan": {"NetworkID": "net-lan", "IPAddress": "", "GlobalIPv6Address": ""}},
        exposed={"80/tcp": {}},
    )
    scan2 = ds.scan_containers()
    assert len(client.api.inspect_calls) == 2
    assert scan2[0].status == "exited"
    assert any(p.host_port == 32768 for p in scan2[0].ports)

    # 2. Exited -> running with new ephemeral PublicPort must re-inspect.
    current_summary = make_summary(
        cid, "web", state="running",
        ports=[{"IP": "0.0.0.0", "PrivatePort": 80, "PublicPort": 32769, "Type": "tcp"}],
        networks={"lan": {"NetworkID": "net-lan", "IPAddress": "192.168.1.50", "GlobalIPv6Address": ""}},
    )
    current_attrs = make_attrs(
        cid, "web", status="running", pid=501,
        port_bindings={"80/tcp": [{"HostIp": "0.0.0.0", "HostPort": ""}]},
        net_ports={"80/tcp": [{"HostIp": "0.0.0.0", "HostPort": "32769"}]},
        networks={"lan": {"NetworkID": "net-lan", "IPAddress": "192.168.1.50", "GlobalIPv6Address": ""}},
        exposed={"80/tcp": {}},
    )
    scan3 = ds.scan_containers()
    assert len(client.api.inspect_calls) == 3
    assert any(p.host_port == 32769 for p in scan3[0].ports)

    # 3. docker rename (Names change) must re-inspect.
    current_summary = {**current_summary, "Names": ["/web-renamed"]}
    current_attrs = {**current_attrs, "Name": "/web-renamed"}
    scan4 = ds.scan_containers()
    assert len(client.api.inspect_calls) == 4
    assert scan4[0].name == "web-renamed"

    # 4. macvlan IP change must re-inspect.
    current_summary = {
        **current_summary,
        "NetworkSettings": {"Networks": {"lan": {
            "NetworkID": "net-lan", "IPAddress": "192.168.1.51", "GlobalIPv6Address": "",
        }}},
    }
    current_attrs = {
        **current_attrs,
        "NetworkSettings": {
            "Ports": {"80/tcp": [{"HostIp": "0.0.0.0", "HostPort": "32769"}]},
            "Networks": {"lan": {
                "NetworkID": "net-lan", "IPAddress": "192.168.1.51", "GlobalIPv6Address": "",
            }},
        },
    }
    scan5 = ds.scan_containers()
    assert len(client.api.inspect_calls) == 5
    assert any(p.host_ip == "192.168.1.51" and p.source == "macvlan" for p in scan5[0].ports)

    # 5. Container recreate (Created timestamp change, and new Id) must re-inspect.
    current_summary = {**current_summary, "Created": 1700000999}
    current_attrs = {**current_attrs, "Config": {**current_attrs["Config"], "Image": "nginx:1.27"}}
    scan6 = ds.scan_containers()
    assert len(client.api.inspect_calls) == 6
    assert scan6[0].image == "nginx:1.27"

    cid2 = "app222222222222333333333333"
    current_summary = {**current_summary, "Id": cid2}
    current_attrs = {**current_attrs, "Id": cid2, "Config": {**current_attrs["Config"], "Image": "nginx:1.28"}}
    scan7 = ds.scan_containers()
    assert len(client.api.inspect_calls) == 7
    assert scan7[0].container_id == cid2
    assert scan7[0].image == "nginx:1.28"


def test_scan_containers_always_reinspects_active_host_and_container_joiner_targets(monkeypatch):
    from docker.models.containers import ContainerCollection
    from backend import docker_scanner as ds

    make_summary, make_attrs = _make_docker_fixtures()
    host_id = "host111111111111000000000000"
    vpn_id = "vpn1234567890abcdef1234567890"
    join_by_name_id = "join111111111111000000000000"
    join_by_prefix_id = "join222222222222000000000000"
    bridge_id = "brg111111111111000000000000"

    summaries = [
        make_summary(host_id, "hostsvc", state="running", ports=[], network_mode="host"),
        make_summary(vpn_id, "vpn", state="running", ports=[], network_mode="bridge"),
        make_summary(join_by_name_id, "app-a", state="running", ports=[], network_mode="container:vpn"),
        make_summary(
            join_by_prefix_id, "app-b", state="running", ports=[],
            network_mode=f"container:{vpn_id[:12]}",
        ),
        make_summary(
            bridge_id, "steady", state="running",
            ports=[{"IP": "0.0.0.0", "PrivatePort": 80, "PublicPort": 8080, "Type": "tcp"}],
            network_mode="bridge",
        ),
    ]
    pids = {
        host_id: 1001,
        vpn_id: 2001,
        join_by_name_id: 3001,
        join_by_prefix_id: 4001,
        bridge_id: 5001,
    }

    def _attrs_for(cid: str) -> dict:
        row = next(r for r in summaries if r["Id"] == cid)
        mode = row["HostConfig"]["NetworkMode"]
        net_ports: dict[str, list[dict]] = {}
        for p in row["Ports"]:
            if p.get("PublicPort") is None:
                continue
            spec = f"{p['PrivatePort']}/{p.get('Type', 'tcp')}"
            net_ports.setdefault(spec, []).append(
                {"HostIp": p.get("IP", "0.0.0.0"), "HostPort": str(p["PublicPort"])},
            )
        return make_attrs(
            cid, row["Names"][0], status="running", pid=pids[cid],
            network_mode=mode, net_ports=net_ports,
        )

    class FakeLowLevelApi:
        def __init__(self):
            self.inspect_calls: list[str] = []

        def containers(self, **_kwargs):
            return list(summaries)

        def inspect_container(self, cid):
            self.inspect_calls.append(cid)
            return _attrs_for(cid)

    class FakeClient:
        def __init__(self):
            self.api = FakeLowLevelApi()
            self.containers = ContainerCollection(client=self)

    client = FakeClient()
    monkeypatch.setattr(ds, "_INSPECT_CACHE", {}, raising=False)
    monkeypatch.setattr(ds, "_docker_client", lambda: client)
    monkeypatch.setattr(ds, "_attach_host_netns_sockets", lambda *_a, **_kw: None)

    first = {c.name: c for c in ds.scan_containers()}
    assert first["hostsvc"].pid == 1001
    assert first["vpn"].pid == 2001
    assert first["app-a"].pid == 3001
    assert first["app-b"].pid == 4001
    assert first["steady"].pid == 5001

    client.api.inspect_calls.clear()
    # Simulate sub-second crash-loop restart changing PIDs while summary stays running / Ports=[].
    pids[host_id] = 1002
    pids[vpn_id] = 2002
    pids[join_by_name_id] = 3002
    pids[join_by_prefix_id] = 4002

    second = {c.name: c for c in ds.scan_containers()}
    assert set(client.api.inspect_calls) == {host_id, vpn_id, join_by_name_id, join_by_prefix_id}
    assert bridge_id not in client.api.inspect_calls
    assert second["hostsvc"].pid == 1002
    assert second["vpn"].pid == 2002
    assert second["app-a"].pid == 3002
    assert second["app-b"].pid == 4002


def test_scan_containers_not_found_evicts_and_api_error_clears_cache(monkeypatch):
    from types import SimpleNamespace
    import docker.errors
    from docker.models.containers import ContainerCollection
    from backend import degradations, docker_scanner as ds

    make_summary, make_attrs = _make_docker_fixtures()
    cid_a = "aaa111111111111000000000000"
    cid_b = "bbb111111111111000000000000"
    mode = {"step": "seed"}

    class FakeLowLevelApi:
        def containers(self, **_kwargs):
            if mode["step"] == "seed":
                return [
                    make_summary(cid_a, "alpha", state="running"),
                    make_summary(cid_b, "beta", state="running"),
                ]
            if mode["step"] == "vanish":
                return [
                    make_summary(cid_a, "alpha", state="exited"),
                    make_summary(cid_b, "beta", state="running"),
                ]
            return [make_summary(cid_b, "beta", state="exited")]

        def inspect_container(self, cid):
            if mode["step"] == "vanish" and cid == cid_a:
                raise docker.errors.NotFound("No such container")
            if mode["step"] == "error":
                resp = SimpleNamespace(status_code=500, reason="Server Error")
                raise docker.errors.APIError("daemon error", response=resp)
            name = "alpha" if cid == cid_a else "beta"
            return make_attrs(cid, name, status="running")

    class FakeClient:
        def __init__(self):
            self.api = FakeLowLevelApi()
            self.containers = ContainerCollection(client=self)

    client = FakeClient()
    monkeypatch.setattr(ds, "_INSPECT_CACHE", {}, raising=False)
    monkeypatch.setattr(ds, "_docker_client", lambda: client)

    degradations.reset()
    try:
        seeded = ds.scan_containers()
        assert [c.name for c in seeded] == ["alpha", "beta"]
        assert set(ds._INSPECT_CACHE) == {cid_a, cid_b}

        mode["step"] = "vanish"
        after_vanish = ds.scan_containers()
        assert [c.name for c in after_vanish] == ["beta"]
        assert cid_a not in ds._INSPECT_CACHE
        assert cid_b in ds._INSPECT_CACHE

        mode["step"] = "error"
        with pytest.raises(ds.ScanUnavailable):
            ds.scan_containers()
        assert ds._INSPECT_CACHE == {}
        assert any(d["source"] == "docker" for d in degradations.recent())
    finally:
        degradations.reset()


def test_scan_containers_404_api_error_lru_cap_and_collection_fallback(monkeypatch):
    from types import SimpleNamespace
    import docker.errors
    from docker.models.containers import ContainerCollection
    from backend import docker_scanner as ds

    make_summary, make_attrs = _make_docker_fixtures()
    c1 = "lru111111111111000000000000"
    c2 = "lru222222222222000000000000"
    c3 = "lru333333333333000000000000"
    gone = "gone44444444444000000000000"

    names_by_id = {c1: "one", c2: "two", c3: "three"}

    class FakeLowLevelApi:
        def containers(self, **_kwargs):
            return [
                make_summary(c1, "one"),
                make_summary(c2, "two"),
                make_summary(c3, "three"),
                make_summary(gone, "vanished"),
            ]

        def inspect_container(self, cid):
            if cid == gone:
                resp = SimpleNamespace(status_code=404, reason="Not Found")
                raise docker.errors.APIError("missing", response=resp)
            return make_attrs(cid, names_by_id[cid])

    class FakeClient:
        def __init__(self):
            self.api = FakeLowLevelApi()
            self.containers = ContainerCollection(client=self)

    monkeypatch.setattr(ds, "_INSPECT_CACHE", {})
    monkeypatch.setattr(ds, "_INSPECT_CACHE_MAX", 2)
    monkeypatch.setattr(ds, "_docker_client", lambda: FakeClient())

    found = ds.scan_containers()
    assert len(found) == 3
    assert list(ds._INSPECT_CACHE) == [c2, c3]

    # Custom test double without client.api falls back to client.containers.list().
    stub_container = SimpleNamespace(
        id="fallback111111111111",
        name="legacy",
        status="running",
        labels={},
        attrs=make_attrs("fallback111111111111", "legacy"),
    )
    fallback_client = SimpleNamespace(
        containers=SimpleNamespace(list=lambda **_kw: [stub_container]),
    )
    monkeypatch.setattr(ds, "_docker_client", lambda: fallback_client)
    fallback_found = ds.scan_containers()
    assert [c.name for c in fallback_found] == ["legacy"]


def test_scan_compose_tree_memoizes_clean_scan_and_skips_dirty_scans(tmp_path, monkeypatch):
    from backend import compose_scanner as cs

    shared = tmp_path / "shared"
    shared.mkdir()
    (shared / "db.yml").write_text("services:\n  db:\n    ports: ['5432:5432']\n", encoding="utf-8")
    app = tmp_path / "app"
    app.mkdir()
    (app / ".env").write_text("APP_PORT=8080\n", encoding="utf-8")
    (app / "compose.yaml").write_text(
        "include:\n  - ../shared/db.yml\n"
        "services:\n  web:\n    ports: ['${APP_PORT}:80']\n",
        encoding="utf-8",
    )

    parse_calls: list[str] = []
    real_uncached = cs._compose_doc_uncached

    def counting(filepath, *a, **kw):
        parse_calls.append(os.path.basename(str(filepath)))
        return real_uncached(filepath, *a, **kw)

    monkeypatch.setattr(cs, "_compose_doc_uncached", counting)

    scan1 = cs.scan_compose_tree(str(tmp_path))
    assert scan1.incomplete is False
    assert scan1.truncated is False
    assert {p.port for p in scan1.ports} == {5432, 8080}
    assert len(parse_calls) == 2

    parse_calls.clear()
    scan2 = cs.scan_compose_tree(str(tmp_path))
    assert parse_calls == []
    assert scan2 == scan1
    assert scan2 is not scan1
    assert scan2.ports is not scan1.ports

    # Incomplete scans must never be cached.
    bad = tmp_path / "broken"
    bad.mkdir()
    (bad / "compose.yaml").write_text("services:\n  web:\n  - [invalid\n", encoding="utf-8")
    parse_calls.clear()
    bad1 = cs.scan_compose_tree(str(tmp_path))
    assert bad1.incomplete is True
    assert parse_calls

    parse_calls.clear()
    bad2 = cs.scan_compose_tree(str(tmp_path))
    assert bad2.incomplete is True
    assert parse_calls

    # Truncated scans must never be cached either.
    (bad / "compose.yaml").unlink()
    parse_calls.clear()
    trunc1 = cs.scan_compose_tree(str(tmp_path), max_files=1)
    assert trunc1.truncated is True
    assert parse_calls

    parse_calls.clear()
    trunc2 = cs.scan_compose_tree(str(tmp_path), max_files=1)
    assert trunc2.truncated is True
    assert parse_calls


def test_scan_compose_tree_cache_invalidates_on_all_filesystem_changes(tmp_path, monkeypatch):
    from backend import compose_scanner as cs

    monkeypatch.setattr(cs, "_TREE_CACHE", {})

    def _rewrite(path, text: str) -> None:
        prev = os.stat(path) if path.exists() else None
        path.write_text(text, encoding="utf-8")
        if prev is not None:
            bumped = max(os.stat(path).st_mtime_ns, prev.st_mtime_ns + 1_000_000_000)
            os.utime(path, ns=(bumped, bumped))

    deep = tmp_path / "deep" / "extra"
    deep.mkdir(parents=True)
    (deep / "g1.yml").write_text("services:\n  g1:\n    ports: ['9101:80']\n", encoding="utf-8")

    common = tmp_path / "common.yml"
    common.write_text("services:\n  base:\n    ports: ['9201:80']\n", encoding="utf-8")

    shared = tmp_path / "shared"
    shared.mkdir()
    inc_file = shared / "inc.yml"
    inc_file.write_text("services:\n  inc:\n    ports: ['9301:80']\n", encoding="utf-8")

    sym_target = tmp_path / "sym-target.yml"
    sym_target.write_text("services:\n  sym:\n    ports: ['9601:80']\n", encoding="utf-8")
    sym_stack = tmp_path / "symstack"
    sym_stack.mkdir()
    os.symlink(sym_target, sym_stack / "compose.yaml")

    app = tmp_path / "app"
    app.mkdir()
    compose_path = app / "compose.yaml"
    compose_path.write_text(
        "env_file:\n  - path: opt.env\n    required: false\n"
        "include:\n  - ../shared/inc.yml\n  - ../deep/extra/*.yml\n"
        "services:\n"
        "  web:\n"
        "    extends:\n"
        "      file: ../common.yml\n"
        "      service: base\n"
        "    ports:\n"
        "      - '${WEB_PORT:-8080}:80'\n"
        "      - '${OPT_PORT:-8089}:81'\n",
        encoding="utf-8",
    )

    parse_calls: list[str] = []
    real_uncached = cs._compose_doc_uncached

    def counting(filepath, *a, **kw):
        parse_calls.append(os.path.basename(str(filepath)))
        return real_uncached(filepath, *a, **kw)

    monkeypatch.setattr(cs, "_compose_doc_uncached", counting)

    def _ports(**kw) -> set[int]:
        scan = cs.scan_compose_tree(str(tmp_path), exclude_dirs=("deep",), **kw)
        assert scan.incomplete is False
        return {p.port for p in scan.ports}

    # Seed cache, then verify an immediate repeat hits the cache with 0 parses.
    assert _ports() == {8080, 8089, 9101, 9201, 9301, 9601}
    assert parse_calls
    parse_calls.clear()
    assert _ports() == {8080, 8089, 9101, 9201, 9301, 9601}
    assert parse_calls == []

    # 1. Edit compose.yaml port.
    _rewrite(compose_path, compose_path.read_text(encoding="utf-8").replace("8080", "8081"))
    assert _ports() == {8081, 8089, 9101, 9201, 9301, 9601}

    # 2. Create previously absent .env and edit existing .env.
    env_path = app / ".env"
    env_path.write_text("WEB_PORT=8085\n", encoding="utf-8")
    assert _ports() == {8085, 8089, 9101, 9201, 9301, 9601}
    _rewrite(env_path, "WEB_PORT=8086\n")
    assert _ports() == {8086, 8089, 9101, 9201, 9301, 9601}

    # 2b. Create previously absent optional env_file.
    (app / "opt.env").write_text("OPT_PORT=8090\n", encoding="utf-8")
    assert _ports() == {8086, 8090, 9101, 9201, 9301, 9601}

    # 3. Create and delete compose.override.yaml.
    override_path = app / "compose.override.yaml"
    override_path.write_text("services:\n  ov:\n    ports: ['9401:80']\n", encoding="utf-8")
    assert 9401 in _ports()
    override_path.unlink()
    assert 9401 not in _ports()

    # 4. Add a new stack subdirectory and delete its compose file.
    stack2 = tmp_path / "stack2"
    stack2.mkdir()
    stack2_file = stack2 / "compose.yaml"
    stack2_file.write_text("services:\n  s2:\n    ports: ['9501:80']\n", encoding="utf-8")
    assert 9501 in _ports()
    stack2_file.unlink()
    assert 9501 not in _ports()

    # 5. Edit included YAML, extends YAML, symlink target, and add file matching include glob.
    _rewrite(inc_file, "services:\n  inc:\n    ports: ['9302:80']\n")
    assert 9302 in _ports() and 9301 not in _ports()

    _rewrite(common, "services:\n  base:\n    ports: ['9202:80']\n")
    assert 9202 in _ports() and 9201 not in _ports()

    _rewrite(sym_target, "services:\n  sym:\n    ports: ['9602:80']\n")
    assert 9602 in _ports() and 9601 not in _ports()

    (deep / "g2.yml").write_text("services:\n  g2:\n    ports: ['9102:80']\n", encoding="utf-8")
    assert {9101, 9102} <= _ports()

    # 6. Atomic os.replace with backdated mtime matching previous mtime (and same byte size).
    before_stat = os.stat(inc_file)
    tmp_inc = shared / ".inc.yml.tmp"
    tmp_inc.write_text("services:\n  inc:\n    ports: ['9303:80']\n", encoding="utf-8")
    os.utime(tmp_inc, ns=(before_stat.st_atime_ns, before_stat.st_mtime_ns))
    os.replace(tmp_inc, inc_file)
    assert 9303 in _ports() and 9302 not in _ports()

    # 7. chmod making a compose file unreadable must invalidate and mark incomplete.
    if os.geteuid() != 0:
        try:
            os.chmod(compose_path, 0)
            unreadable = cs.scan_compose_tree(str(tmp_path), exclude_dirs=("deep",))
            assert unreadable.incomplete is True
            assert 8086 not in {p.port for p in unreadable.ports}
        finally:
            os.chmod(compose_path, 0o644)
        assert 8086 in _ports()


def test_scan_compose_tree_mid_walk_file_creation_never_poisons_cache(tmp_path, monkeypatch):
    from backend import compose_scanner as cs

    monkeypatch.setattr(cs, "_TREE_CACHE", {})
    app = tmp_path / "app"
    app.mkdir()

    # 1. File created right after directory listing / before _record_dir completes.
    created = {"done": False}
    real_record_dir = cs._record_dir

    def race_record_dir(path, *args, **kwargs):
        if not created["done"] and os.path.abspath(os.fspath(path)) == os.path.abspath(str(app)):
            created["done"] = True
            (app / "compose.yaml").write_text(
                "services:\n  hass:\n    ports: ['8123:80']\n", encoding="utf-8",
            )
        return real_record_dir(path, *args, **kwargs)

    monkeypatch.setattr(cs, "_record_dir", race_record_dir)

    scan1 = cs.scan_compose_tree(str(tmp_path))
    assert scan1.incomplete is False
    assert 8123 in {p.port for p in scan1.ports}

    scan2 = cs.scan_compose_tree(str(tmp_path))
    assert scan2.incomplete is False
    assert 8123 in {p.port for p in scan2.ports}

    # 2. Same-nanosecond / backdated directory mtime change still invalidates via entry manifest.
    before_dir = os.stat(app)
    extra = app / "compose.extra.yaml"
    extra.write_text("services:\n  extra:\n    ports: ['8124:80']\n", encoding="utf-8")
    os.utime(app, ns=(before_dir.st_atime_ns, before_dir.st_mtime_ns))
    scan3 = cs.scan_compose_tree(str(tmp_path))
    assert {8123, 8124} <= {p.port for p in scan3.ports}

    # 3. Persistent mid-scan mutation across all 3 attempts fails closed without caching.
    cs.clear_cache()
    counter = {"n": 0}
    real_uncached = cs._compose_doc_uncached

    def mutate_on_read(filepath, *args, **kwargs):
        result = real_uncached(filepath, *args, **kwargs)
        if os.path.basename(str(filepath)) == "compose.yaml" and counter["n"] < 3:
            counter["n"] += 1
            port = 8130 + counter["n"]
            compose_file = app / "compose.yaml"
            prev = os.stat(compose_file)
            compose_file.write_text(
                f"services:\n  hass:\n    ports: ['{port}:80']\n", encoding="utf-8",
            )
            bumped = max(os.stat(compose_file).st_mtime_ns, prev.st_mtime_ns + 1_000_000_000)
            os.utime(compose_file, ns=(bumped, bumped))
        return result

    monkeypatch.setattr(cs, "_compose_doc_uncached", mutate_on_read)
    raced = cs.scan_compose_tree(str(tmp_path))
    assert counter["n"] == 3
    assert raced.incomplete is True
    assert cs._TREE_CACHE == {}

    # Next clean scan reads the latest content (8133) and populates cache.
    clean = cs.scan_compose_tree(str(tmp_path))
    assert clean.incomplete is False
    assert 8133 in {p.port for p in clean.ports}
    assert len(cs._TREE_CACHE) == 1

    # 4. Unrelated temp/log file churn inside a stack dir must NOT mark the scan incomplete
    # or force a cache miss.
    cs.clear_cache()
    noise_writes = {"n": 0}

    def write_unrelated_noise(filepath, *args, **kwargs):
        result = real_uncached(filepath, *args, **kwargs)
        if os.path.basename(str(filepath)) == "compose.yaml":
            noise_writes["n"] += 1
            (app / f"noise-{noise_writes['n']}.log").write_text("tick\n", encoding="utf-8")
            (app / "app.log.tmp").write_text(f"{noise_writes['n']}\n", encoding="utf-8")
        return result

    monkeypatch.setattr(cs, "_compose_doc_uncached", write_unrelated_noise)
    noisy = cs.scan_compose_tree(str(tmp_path))
    assert noisy.incomplete is False
    assert noise_writes["n"] == 1
    assert 8133 in {p.port for p in noisy.ports}
    assert len(cs._TREE_CACHE) == 1

    # Additional unrelated file writes keep the cached Compose tree valid (0 re-parses).
    (app / "db.sqlite-journal").write_text("wal", encoding="utf-8")
    cached_noisy = cs.scan_compose_tree(str(tmp_path))
    assert cached_noisy.incomplete is False
    assert noise_writes["n"] == 1
    assert 8133 in {p.port for p in cached_noisy.ports}


def test_scan_compose_tree_fails_closed_on_subdir_metadata_eio(tmp_path, monkeypatch):
    import errno
    from backend import compose_scanner as cs

    monkeypatch.setattr(cs, "_TREE_CACHE", {})
    sub = tmp_path / "svc"
    sub.mkdir()
    (sub / "compose.yaml").write_text(
        "services:\n  web:\n    ports: ['8210:80']\n", encoding="utf-8",
    )

    fault = {"active": True}
    real_scandir = os.scandir

    class _FaultyEntry:
        def __init__(self, wrapped):
            self._wrapped = wrapped
            self.name = wrapped.name
            self.path = wrapped.path

        def is_symlink(self):
            return self._wrapped.is_symlink()

        def is_dir(self, *, follow_symlinks=True):
            if fault["active"] and self.name == "svc":
                raise OSError(errno.EIO, "I/O error")
            return self._wrapped.is_dir(follow_symlinks=follow_symlinks)

        def is_file(self, *, follow_symlinks=True):
            return self._wrapped.is_file(follow_symlinks=follow_symlinks)

        def stat(self, *, follow_symlinks=True):
            return self._wrapped.stat(follow_symlinks=follow_symlinks)

    class _FaultyScandir:
        def __init__(self, path):
            self._cm = real_scandir(path)

        def __enter__(self):
            return [_FaultyEntry(e) for e in self._cm.__enter__()]

        def __exit__(self, *args):
            return self._cm.__exit__(*args)

    monkeypatch.setattr(cs.os, "scandir", lambda path: _FaultyScandir(path))

    failed = cs.scan_compose_tree(str(tmp_path))
    assert failed.incomplete is True
    assert cs._TREE_CACHE == {}

    # Once EIO clears, next scan succeeds and discovers 8210 WITHOUT manually clearing caches.
    fault["active"] = False
    recovered = cs.scan_compose_tree(str(tmp_path))
    assert recovered.incomplete is False
    assert 8210 in {p.port for p in recovered.ports}
    assert len(cs._TREE_CACHE) == 1

    # Re-injecting EIO after the cache is warm must also fail closed (not return stale cache).
    fault["active"] = True
    failed_warm = cs.scan_compose_tree(str(tmp_path))
    assert failed_warm.incomplete is True
    assert cs._TREE_CACHE == {}
    fault["active"] = False


def test_scan_compose_tree_ns_mode_single_observation_fails_closed_on_eio(tmp_path, monkeypatch):
    import errno
    from backend import compose_scanner as cs

    monkeypatch.setattr(cs, "_TREE_CACHE", {})
    host_ns = tmp_path / "host_netns"
    host_ns.write_text("", encoding="utf-8")
    ns_target = tmp_path / "MyNet"
    os.symlink(host_ns, ns_target)

    app = tmp_path / "app"
    app.mkdir()
    (app / "compose.yaml").write_text(
        "services:\n"
        "  svc:\n"
        f"    network_mode: 'ns:{ns_target}'\n"
        "    expose:\n"
        "      - '8333'\n",
        encoding="utf-8",
    )

    real_stat = os.stat
    real_lstat = os.lstat
    fault = {"eio": True, "stat_calls": 0}

    def hooked_stat(path, *args, **kwargs):
        spath = os.fspath(path)
        if spath == "/proc/1/ns/net":
            return real_stat(host_ns, *args, **kwargs)
        if spath == str(ns_target):
            fault["stat_calls"] += 1
            if fault["eio"]:
                raise OSError(errno.EIO, "I/O error")
        return real_stat(path, *args, **kwargs)

    def hooked_lstat(path, *args, **kwargs):
        spath = os.fspath(path)
        if spath == "/proc/1/ns/net":
            return real_lstat(host_ns, *args, **kwargs)
        return real_lstat(path, *args, **kwargs)

    monkeypatch.setattr(os, "stat", hooked_stat)
    monkeypatch.setattr(os, "lstat", hooked_lstat)

    failed = cs.scan_compose_tree(str(app))
    assert failed.incomplete is True
    assert cs._TREE_CACHE == {}

    # Heal EIO and rescan WITHOUT clearing caches: must immediately detect 8333.
    fault["eio"] = False
    fault["stat_calls"] = 0
    recovered = cs.scan_compose_tree(str(app))
    assert recovered.incomplete is False
    assert 8333 in {p.port for p in recovered.ports}
    assert len(cs._TREE_CACHE) == 1
    # Single observation during parsing + 1 validation check = 2 total (never 3+ from double stat).
    assert fault["stat_calls"] == 2

    # Mid-scan ns_target change between two services in the same compose file must fail closed.
    cs.clear_cache()
    other_ns = tmp_path / "other_netns"
    other_ns.write_text("", encoding="utf-8")
    (app / "compose.yaml").write_text(
        "services:\n"
        "  svc1:\n"
        f"    network_mode: 'ns:{ns_target}'\n"
        "    expose: ['8333']\n"
        "  svc2:\n"
        f"    network_mode: 'ns:{ns_target}'\n"
        "    expose: ['8334']\n",
        encoding="utf-8",
    )
    flips = {"count": 0}
    prev_hooked_stat = hooked_stat

    def flipping_stat(path, *args, **kwargs):
        spath = os.fspath(path)
        if spath == str(ns_target):
            flips["count"] += 1
            if flips["count"] == 2:
                ns_target.unlink()
                os.symlink(other_ns, ns_target)
        return prev_hooked_stat(path, *args, **kwargs)

    monkeypatch.setattr(os, "stat", flipping_stat)
    inconsistent = cs.scan_compose_tree(str(app))
    assert inconsistent.incomplete is True
    assert cs._TREE_CACHE == {}


def test_scan_compose_tree_cache_invalidates_on_ns_mode_target_change(tmp_path, monkeypatch):
    from backend import compose_scanner as cs

    monkeypatch.setattr(cs, "_TREE_CACHE", {})
    host_ns = tmp_path / "host_netns"
    host_ns.write_text("", encoding="utf-8")
    ns_target = tmp_path / "MyNet"

    def fake_is_host_netns(mode: str | None) -> bool:
        text = (mode or "").strip()
        if text.lower() == "host":
            return True
        if not text.lower().startswith("ns:"):
            return False
        path = text.split(":", 1)[1].strip()
        try:
            return os.path.exists(path) and os.path.samestat(os.stat(path), os.stat(host_ns))
        except OSError:
            return False

    monkeypatch.setattr(cs, "is_host_netns_mode", fake_is_host_netns)

    app = tmp_path / "app"
    app.mkdir()
    (app / "compose.yaml").write_text(
        "services:\n"
        "  svc:\n"
        f"    network_mode: 'ns:{ns_target}'\n"
        "    expose:\n"
        "      - '8333'\n",
        encoding="utf-8",
    )

    parse_calls: list[str] = []
    real_uncached = cs._compose_doc_uncached

    def counting(filepath, *args, **kwargs):
        parse_calls.append(str(filepath))
        return real_uncached(filepath, *args, **kwargs)

    monkeypatch.setattr(cs, "_compose_doc_uncached", counting)

    # 1. Target does not exist -> 8333 absent, repeat hits cache.
    scan1 = cs.scan_compose_tree(str(app))
    assert 8333 not in {p.port for p in scan1.ports}
    assert len(parse_calls) == 1

    parse_calls.clear()
    scan1_cached = cs.scan_compose_tree(str(app))
    assert scan1_cached == scan1
    assert parse_calls == []

    # 2. Broken symlink created -> lstat changes, cache invalidates.
    os.symlink(tmp_path / "does-not-exist", ns_target)
    scan2 = cs.scan_compose_tree(str(app))
    assert 8333 not in {p.port for p in scan2.ports}
    assert len(parse_calls) == 1

    # 3. Symlink repointed to host netns without touching compose.yaml -> 8333 detected!
    ns_target.unlink()
    os.symlink(host_ns, ns_target)
    parse_calls.clear()
    scan3 = cs.scan_compose_tree(str(app))
    assert 8333 in {p.port for p in scan3.ports}
    assert len(parse_calls) == 1

    # 4. Symlink removed -> cache invalidates and 8333 disappears.
    ns_target.unlink()
    parse_calls.clear()
    scan4 = cs.scan_compose_tree(str(app))
    assert 8333 not in {p.port for p in scan4.ports}
    assert len(parse_calls) == 1


def test_compose_include_glob_aborts_lazily_on_file_budget(tmp_path, monkeypatch):
    from backend import compose_scanner as cs

    monkeypatch.setattr(cs, "_TREE_CACHE", {})
    sub = tmp_path / "sub"
    sub.mkdir()
    for idx in range(5):
        (sub / f"f{idx:04d}.yml").write_text(
            f"services:\n  s{idx}:\n    ports: ['{8100 + idx}:80']\n", encoding="utf-8",
        )
    (tmp_path / "compose.yml").write_text("include:\n  - sub/*.yml\n", encoding="utf-8")

    consumed = 0

    def huge_iglob(pattern):
        nonlocal consumed
        for idx in range(1000):
            consumed += 1
            yield str(sub / f"f{idx % 5:04d}.yml") if idx < 5 else str(sub / f"f{idx:04d}.yml")

    monkeypatch.setattr(cs._glob, "iglob", huge_iglob)

    scan = cs.scan_compose_tree(str(tmp_path), max_files=2)
    assert scan.truncated is True
    assert scan.incomplete is True
    assert consumed <= 4

    # Direct _include_specs test with empty seen budget also aborts lazily.
    consumed = 0
    budget = cs._FileBudget(limit=2)
    with pytest.raises(cs._ComposeFileLimit):
        cs._include_specs(
            ["sub/*.yml"], tmp_path, owner_file="compose.yml",
            scan_root=os.path.realpath(tmp_path), file_budget=budget,
        )
    assert consumed <= 3


def test_scan_containers_rejects_mismatched_summary_and_attrs_from_cache(monkeypatch):
    from types import SimpleNamespace
    from docker.models.containers import ContainerCollection
    from backend import docker_scanner as ds

    make_summary, make_attrs = _make_docker_fixtures()
    cid = "mac111111111111222222222222"
    running_summary = make_summary(
        cid, "gw", state="running", ports=[],
        networks={"lan": {"NetworkID": "net-lan", "IPAddress": "192.168.1.80", "GlobalIPv6Address": ""}},
    )
    exited_attrs = make_attrs(
        cid, "gw", status="exited", pid=0,
        networks={"lan": {"NetworkID": "net-lan", "IPAddress": "", "GlobalIPv6Address": ""}},
        exposed={"8443/tcp": {}},
    )
    running_attrs = make_attrs(
        cid, "gw", status="running", pid=900,
        networks={"lan": {"NetworkID": "net-lan", "IPAddress": "192.168.1.80", "GlobalIPv6Address": ""}},
        exposed={"8443/tcp": {}},
    )

    step = {"inspect": 0}

    class FakeLowLevelApi:
        def __init__(self):
            self.inspect_calls: list[str] = []

        def containers(self, **_kwargs):
            return [running_summary]

        def inspect_container(self, target_cid):
            self.inspect_calls.append(target_cid)
            step["inspect"] += 1
            if step["inspect"] == 1:
                return exited_attrs
            return running_attrs

    class FakeNetworks:
        def get(self, _net_id):
            return SimpleNamespace(attrs={"Driver": "macvlan"})

    class FakeClient:
        def __init__(self):
            self.api = FakeLowLevelApi()
            self.containers = ContainerCollection(client=self)
            self.networks = FakeNetworks()

    client = FakeClient()
    monkeypatch.setattr(ds, "_INSPECT_CACHE", {})
    monkeypatch.setattr(ds, "_LAST_PUBLISH", {})
    monkeypatch.setattr(ds, "_NET_DRIVER", {})
    monkeypatch.setattr(ds, "_docker_client", lambda: client)

    # Scan 1: list saw running, inspect #1 saw exited, retry #2 sees running -> succeeds on first scan!
    scan1 = ds.scan_containers()
    assert len(client.api.inspect_calls) == 2
    assert scan1[0].status == "running"
    assert any(p.host_port == 8443 and p.host_ip == "192.168.1.80" for p in scan1[0].ports)
    assert cid in ds._INSPECT_CACHE

    # Persistent contradiction (empty {}, mismatched port, or persistent exited) must fail closed.
    from backend import degradations
    for bad_attrs in (
        {},
        exited_attrs,
        make_attrs(
            cid, "gw", status="running", pid=900,
            net_ports={"80/tcp": [{"HostIp": "0.0.0.0", "HostPort": "8444"}]},
            networks={"lan": {"NetworkID": "net-lan", "IPAddress": "192.168.1.80", "GlobalIPv6Address": ""}},
        ),
    ):
        ds.clear_caches()
        degradations.reset()
        bad_calls = {"n": 0}

        class BadLowLevelApi:
            def containers(self, **_kwargs):
                return [make_summary(
                    cid, "gw", state="running",
                    ports=[{"IP": "0.0.0.0", "PrivatePort": 80, "PublicPort": 8443, "Type": "tcp"}],
                    networks={"lan": {"NetworkID": "net-lan", "IPAddress": "192.168.1.80", "GlobalIPv6Address": ""}},
                )]

            def inspect_container(self, _target_cid):
                bad_calls["n"] += 1
                return bad_attrs

        bad_client = SimpleNamespace(
            api=BadLowLevelApi(),
            networks=FakeNetworks(),
        )
        bad_client.containers = ContainerCollection(client=bad_client)
        monkeypatch.setattr(ds, "_docker_client", lambda: bad_client)
        with pytest.raises(ds.ScanUnavailable):
            ds.scan_containers()
        assert bad_calls["n"] == 2
        assert ds._INSPECT_CACHE == {}
        assert any(d["source"] == "docker" for d in degradations.recent())

    # Active host-net container whose inspect contradicts list (empty {} or exited) also fails closed.
    host_cid = "hst111111111111222222222222"
    for bad_host_attrs in ({}, make_attrs(host_cid, "hostsvc", status="exited", network_mode="host")):
        ds.clear_caches()

        class BadHostApi:
            def containers(self, **_kwargs):
                return [make_summary(host_cid, "hostsvc", state="running", ports=[], network_mode="host")]

            def inspect_container(self, _target_cid):
                return bad_host_attrs

        bad_host_client = SimpleNamespace(api=BadHostApi(), networks=FakeNetworks())
        bad_host_client.containers = ContainerCollection(client=bad_host_client)
        monkeypatch.setattr(ds, "_docker_client", lambda: bad_host_client)
        with pytest.raises(ds.ScanUnavailable):
            ds.scan_containers()
        assert ds._INSPECT_CACHE == {}

    # Unit-check _summary_matches_attrs directly on every consistency dimension.
    row = make_summary(
        cid, "gw", state="running",
        ports=[{"IP": "0.0.0.0", "PrivatePort": 80, "PublicPort": 8080, "Type": "tcp"}],
        network_mode="bridge",
        networks={"lan": {"NetworkID": "net-lan", "IPAddress": "192.168.1.80", "GlobalIPv6Address": ""}},
    )
    good = make_attrs(
        cid, "gw", status="running", network_mode="bridge",
        net_ports={"80/tcp": [{"HostIp": "0.0.0.0", "HostPort": "8080"}]},
        networks={"lan": {"NetworkID": "net-lan", "IPAddress": "192.168.1.80", "GlobalIPv6Address": ""}},
    )
    good["State"]["Running"] = True
    good["State"]["Paused"] = False
    good["State"]["Restarting"] = False
    assert ds._summary_matches_attrs(row, good) is True
    assert ds._summary_matches_attrs(row, {}) is False
    assert ds._summary_matches_attrs(row, {**good, "Id": "other"}) is False
    assert ds._summary_matches_attrs(row, {**good, "State": {"Status": "exited"}}) is False
    assert ds._summary_matches_attrs(row, {**good, "State": {"Status": "running", "Running": False}}) is False
    assert ds._summary_matches_attrs(row, {**good, "State": {"Status": "running", "Paused": True}}) is False
    assert ds._summary_matches_attrs(row, {**good, "State": {"Status": "running", "Restarting": True}}) is False
    assert ds._summary_matches_attrs(row, {**good, "Name": "/renamed"}) is False
    assert ds._summary_matches_attrs(row, {**good, "HostConfig": {"NetworkMode": "host"}}) is False
    assert ds._summary_matches_attrs(row, {
        **good,
        "NetworkSettings": {
            "Ports": good["NetworkSettings"]["Ports"],
            "Networks": {"lan": {"NetworkID": "net-lan", "IPAddress": "192.168.1.99", "GlobalIPv6Address": ""}},
        },
    }) is False
    assert ds._summary_matches_attrs(row, {
        **good,
        "NetworkSettings": {
            "Ports": {"80/tcp": [{"HostIp": "0.0.0.0", "HostPort": "8081"}]},
            "Networks": good["NetworkSettings"]["Networks"],
        },
    }) is False


def test_scan_containers_inspect_cache_expires_after_ttl(monkeypatch):
    from docker.models.containers import ContainerCollection
    from backend import docker_scanner as ds

    make_summary, make_attrs = _make_docker_fixtures()
    cid = "ttl111111111111222222222222"
    summary = make_summary(
        cid, "web", state="running",
        ports=[{"IP": "0.0.0.0", "PrivatePort": 80, "PublicPort": 8080, "Type": "tcp"}],
    )
    attrs = make_attrs(
        cid, "web", status="running", pid=100,
        port_bindings={"80/tcp": [{"HostIp": "0.0.0.0", "HostPort": "8080"}]},
        net_ports={"80/tcp": [{"HostIp": "0.0.0.0", "HostPort": "8080"}]},
    )

    clock = {"now": 100.0}
    monkeypatch.setattr(ds.time, "monotonic", lambda: clock["now"])

    class FakeLowLevelApi:
        def __init__(self):
            self.inspect_calls: list[str] = []

        def containers(self, **_kwargs):
            return [summary]

        def inspect_container(self, target_cid):
            self.inspect_calls.append(target_cid)
            return attrs

    class FakeClient:
        def __init__(self):
            self.api = FakeLowLevelApi()
            self.containers = ContainerCollection(client=self)

    client = FakeClient()
    monkeypatch.setattr(ds, "_INSPECT_CACHE", {})
    monkeypatch.setattr(ds, "_docker_client", lambda: client)

    ds.scan_containers()
    assert len(client.api.inspect_calls) == 1

    clock["now"] = 159.0
    ds.scan_containers()
    assert len(client.api.inspect_calls) == 1

    clock["now"] = 161.0
    ds.scan_containers()
    assert len(client.api.inspect_calls) == 2


@pytest.mark.parametrize(
    ("moby_status", "state_flags", "expect_cached"),
    [
        ("created", {"Running": False, "Paused": False, "Restarting": False, "Dead": False}, True),
        ("running", {"Running": True, "Paused": False, "Restarting": False, "Dead": False}, True),
        ("paused", {"Running": True, "Paused": True, "Restarting": False, "Dead": False}, True),
        ("paused", {"Running": False, "Paused": True, "Restarting": False, "Dead": False}, True),
        ("restarting", {"Running": True, "Paused": False, "Restarting": True, "Dead": False}, True),
        ("restarting", {"Running": False, "Paused": False, "Restarting": True, "Dead": False}, True),
        ("removing", {"Running": False, "Paused": False, "Restarting": False, "Dead": False, "RemovalInProgress": True}, True),
        ("removing", {"Running": True, "Paused": False, "Restarting": False, "Dead": False, "RemovalInProgress": True}, True),
        ("exited", {"Running": False, "Paused": False, "Restarting": False, "Dead": False}, True),
        ("dead", {"Running": False, "Paused": False, "Restarting": False, "Dead": True}, True),
    ],
)
def test_scan_containers_accepts_all_moby_and_podman_container_states(
    monkeypatch, moby_status, state_flags, expect_cached,
):
    from docker.models.containers import ContainerCollection
    from backend import docker_scanner as ds

    make_summary, make_attrs = _make_docker_fixtures()
    cid = f"st_{moby_status}_1111111111112222"[:28]
    has_binding = moby_status in ("running", "paused", "restarting")
    summary = make_summary(
        cid,
        f"svc-{moby_status}",
        state=moby_status,
        ports=(
            [{"IP": "0.0.0.0", "PrivatePort": 80, "PublicPort": 8088, "Type": "tcp"}]
            if has_binding
            else []
        ),
    )
    attrs = make_attrs(
        cid,
        f"svc-{moby_status}",
        status=moby_status,
        pid=4242 if state_flags.get("Running") else 0,
        port_bindings={"80/tcp": [{"HostIp": "0.0.0.0", "HostPort": "8088"}]},
        net_ports=(
            {"80/tcp": [{"HostIp": "0.0.0.0", "HostPort": "8088"}]}
            if has_binding
            else {}
        ),
    )
    attrs["State"].update(state_flags)

    class FakeLowLevelApi:
        def __init__(self):
            self.inspect_calls: list[str] = []

        def containers(self, **_kwargs):
            return [summary]

        def inspect_container(self, target_cid):
            self.inspect_calls.append(target_cid)
            return attrs

    class FakeClient:
        def __init__(self):
            self.api = FakeLowLevelApi()
            self.containers = ContainerCollection(client=self)

    client = FakeClient()
    monkeypatch.setattr(ds, "_INSPECT_CACHE", {})
    monkeypatch.setattr(ds, "_docker_client", lambda: client)

    first = ds.scan_containers()
    assert len(first) == 1
    assert first[0].status == moby_status
    assert any(p.host_port == 8088 for p in first[0].ports)
    assert (cid in ds._INSPECT_CACHE) is expect_cached

    second = ds.scan_containers()
    assert len(second) == 1
    assert len(client.api.inspect_calls) == (1 if expect_cached else 2)


@pytest.mark.parametrize(
    "bad_list_payload",
    [
        None,
        {"message": "bad gateway from socket proxy"},
        "not-a-list",
        [None],
        ["raw-id"],
        [{"Names": ["/missing-id"], "State": "running"}],
        [{"Id": "", "Names": ["/empty-id"], "State": "running"}],
        [{"Id": "   ", "Names": ["/blank-id"], "State": "running"}],
    ],
)
def test_scan_containers_fails_closed_on_malformed_list_payload(monkeypatch, bad_list_payload):
    from docker.models.containers import ContainerCollection
    from backend import degradations, docker_scanner as ds

    class BrokenProxyApi:
        def containers(self, **_kwargs):
            return bad_list_payload

        def inspect_container(self, _cid):
            raise AssertionError("inspect must not run on malformed container list")

    class FakeClient:
        def __init__(self):
            self.api = BrokenProxyApi()
            self.containers = ContainerCollection(client=self)

    ds.clear_caches()
    degradations.reset()
    monkeypatch.setattr(ds, "_INSPECT_CACHE", {"stale": (("fp",), {}, 1.0)})
    monkeypatch.setattr(ds, "_docker_client", lambda: FakeClient())
    ds._mark_available(True)

    with pytest.raises(ds.ScanUnavailable):
        ds.scan_containers()
    assert ds._INSPECT_CACHE == {}
    assert ds._AVAIL is False
    assert any(d["source"] == "docker" for d in degradations.recent())


def test_compose_truncation_skips_hashing_unscanned_candidates(tmp_path, monkeypatch):
    from backend import compose_scanner as cs

    monkeypatch.setattr(cs, "_TREE_CACHE", {})
    for idx in range(500):
        (tmp_path / f"compose.{idx:04d}.yml").write_text(
            f"services:\n  app:\n    ports: ['{10000 + idx}:80']\n",
            encoding="utf-8",
        )

    real_path_sig = cs._path_sig
    sig_calls = 0

    def counting_path_sig(path):
        nonlocal sig_calls
        sig_calls += 1
        return real_path_sig(path)

    monkeypatch.setattr(cs, "_path_sig", counting_path_sig)
    scan = cs.scan_compose_tree(str(tmp_path), max_files=2)
    assert scan.truncated is True
    assert scan.files_scanned == 2
    assert sig_calls < 15
    assert cs._TREE_CACHE == {}
