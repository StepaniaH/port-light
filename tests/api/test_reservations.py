"""Reservation allocation, ownership, and failure handling."""

from concurrent.futures import ThreadPoolExecutor
import sqlite3
import threading
import secrets
import json

import pytest
from fastapi.testclient import TestClient

from backend import agent_events, history, main, port_store
from backend.compose_scanner import ComposeScan


def test_reservation_request_replays_after_restart_without_rescanning(monkeypatch, tmp_path):
    headers = {"Idempotency-Key": secrets.token_urlsafe(32)}
    body = {"start": 45000, "end": 45001, "ttl": None}
    with TestClient(main.app) as client:
        first = client.post("/api/reservations", json=body, headers=headers)
        assert first.status_code == 200
        assert first.json()["ports"] == [45000]
        port_store._FILE_MEMO.clear()
        main._monitor.reset()
        monkeypatch.setattr(main, "_allocation_snapshot", lambda *a: pytest.fail("replay rescanned"))
        replay = client.post("/api/reservations", json=body, headers=headers)
        assert replay.json() == first.json()
        recovered = client.get("/api/reservations/request", headers=headers)
        assert recovered.json() == first.json()
        changed = client.post("/api/reservations", json={**body, "label": "different"}, headers=headers)
        assert changed.status_code == 409
    assert len(port_store.get_manual_ports()) == 1
    stored = (tmp_path / "port_light.json").read_text()
    assert headers["Idempotency-Key"] not in stored
    assert first.json()["reservations"][0]["token"] not in stored


def test_released_request_never_allocates_again():
    headers = {"Idempotency-Key": secrets.token_urlsafe(32)}
    with TestClient(main.app) as client:
        body = {"start": 45000, "end": 45001, "ttl": None}
        first = client.post("/api/reservations", json=body, headers=headers)
        assert first.status_code == 200
        token = first.json()["reservations"][0]["token"]
        assert client.delete("/api/reservations/45000", headers={"X-Reservation-Token": token}).status_code == 200
        assert client.post("/api/reservations", json=body, headers=headers).status_code == 409
        assert client.get("/api/reservations/request", headers=headers).status_code == 409
    assert port_store.get_manual_ports() == []


def test_legacy_get_cannot_create_reservations():
    with TestClient(main.app) as client:
        assert client.get("/api/ports/suggest?reserve=true").status_code == 405
        assert client.get("/api/ports/suggest?ttl=60").status_code == 405
    assert port_store.get_manual_ports() == []


def test_request_and_claim_are_saved_atomically(monkeypatch, tmp_path):
    port_store.add_manual_port(45010)
    before = json.loads((tmp_path / "port_light.json").read_text())
    monkeypatch.setattr(port_store, "_save", lambda data: (_ for _ in ()).throw(port_store.StoreWriteError("disk full")))
    with TestClient(main.app) as client:
        res = client.post("/api/reservations", json={"start": 45000, "end": 45000},
                          headers={"Idempotency-Key": secrets.token_urlsafe(32)})
    assert res.status_code == 500
    assert json.loads((tmp_path / "port_light.json").read_text()) == before


@pytest.fixture
def compose_dir():
    from pathlib import Path
    import tempfile

    base = "/tmp" if Path("/tmp").is_dir() else None
    with tempfile.TemporaryDirectory(dir=base) as directory:
        yield Path(directory)


@pytest.mark.parametrize("declaration", [
    'ports: ["20000-24096:20000-24096"]',
    'ports: [{published: "20000-24096", target: 80}]',
    'network_mode: host\n    expose: ["20000-24096"]',
])
def test_oversized_compose_range_cannot_certify_free_ports(monkeypatch, compose_dir, declaration):
    from backend.compose_scanner import scan_compose_tree

    (compose_dir / "compose.yml").write_text("services:\n  sample:\n    " + declaration + "\n")
    monkeypatch.setenv("COMPOSE_SCAN_DIR", str(compose_dir))
    monkeypatch.setattr(main, "scan_compose_tree", scan_compose_tree)
    with TestClient(main.app) as client:
        summary = client.get("/api/ports").json()["summary"]
        assert summary["scan_complete"] is False
        assert summary["compose_incomplete"] is True
        assert summary["free"] is None
        assert client.get("/api/ports/20128").status_code == 503
        assert client.get("/api/ports/suggest?start=20128&end=20128").status_code == 503
        assert client.post("/api/manual-ports/batch", json={"start": 20128, "end": 20128}).status_code == 503
    assert port_store.get_manual_ports() == []


@pytest.fixture(autouse=True)
def isolated(monkeypatch, tmp_path):
    monkeypatch.setenv("PORT_LIGHT_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("HISTORY_RETENTION_DAYS", "7")
    for key in ("AUTH_USER", "AUTH_PASSWORD", "AGENT_TOKEN", "HIDDEN_UNLOCK_PASSWORD"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setattr(main, "scan_containers", lambda: [])
    monkeypatch.setattr(main, "scan_listening_ports", lambda **kw: [])
    monkeypatch.setattr(main, "scan_compose_tree", lambda *a, **kw: ComposeScan())
    main._monitor.reset()
    history.reset()
    agent_events.reset()
    yield
    history.reset()
    agent_events.reset()


def test_concurrent_reservations_do_not_claim_the_same_port(monkeypatch):
    barrier = threading.Barrier(2)
    allocate = port_store.allocate_reservation

    def together(*args, **kwargs):
        barrier.wait(timeout=5)
        return allocate(*args, **kwargs)

    monkeypatch.setattr(port_store, "allocate_reservation", together)

    with TestClient(main.app) as client:
        def reserve(label):
            res = client.post("/api/reservations", json={"require_count": False, **{
                "start": 45000, "end": 45001, "label": label,
            }}, headers={"Idempotency-Key": secrets.token_urlsafe(32)})
            assert res.status_code == 200
            return res.json()["reserved"]

        with ThreadPoolExecutor(max_workers=2) as pool:
            claims = list(pool.map(reserve, ("first", "second")))
    assert sorted(p for claim in claims for p in claim) == [45000, 45001]
    assert len(port_store.get_manual_ports()) == 2


def claim(client, **params):
    response = client.post("/api/reservations", json={"require_count": False, **{
        "start": 45000, "end": 45000, "ttl": 60, **params,
    }}, headers={"Idempotency-Key": secrets.token_urlsafe(32)})
    assert response.status_code == 200
    return response.json()["reservations"][0]


def test_only_matching_reservation_can_be_released(monkeypatch):
    monkeypatch.setattr(port_store, "_now", lambda: 1000)
    with TestClient(main.app) as client:
        first = claim(client)
        url = "/api/reservations/45000"
        assert client.delete(url).status_code == 403
        assert client.delete(url, headers={"X-Reservation-Token": "wrong"}).status_code == 409
        for method, path, body in (
            ("POST", "/api/manual-ports", {"port": 45000}),
            ("PATCH", "/api/manual-ports/45000", {"label": "overwrite"}),
            ("DELETE", "/api/manual-ports/45000", None),
        ):
            assert client.request(method, path, json=body).status_code == 409
        monkeypatch.setattr(port_store, "_now", lambda: 1061)
        second = claim(client)
        assert second["token"] != first["token"]
        assert client.delete(url, headers={"X-Reservation-Token": first["token"]}).status_code == 409
        assert client.delete(url, headers={"X-Reservation-Token": second["token"]}).status_code == 200
        assert port_store.get_manual_ports() == []


def test_release_does_not_delete_legacy_manual_entry():
    port_store.add_manual_port(45000, "manual")
    with TestClient(main.app) as client:
        response = client.delete("/api/reservations/45000", headers={"X-Reservation-Token": "anything"})
    assert response.status_code == 409
    assert port_store.get_manual_ports()[0]["label"] == "manual"


def test_reservation_secrets_are_not_disclosed(tmp_path):
    with TestClient(main.app) as client:
        reservation = claim(client)
        for path in ("/api/manual-ports", "/api/ports", "/api/meta"):
            response = client.get(path)
            assert response.status_code == 200
            assert reservation["token"] not in response.text
            assert "reservation_hash" not in response.text
    assert reservation["token"] not in (tmp_path / "port_light.json").read_text()


def test_failed_batch_write_leaves_no_phantom_reservations(monkeypatch, tmp_path):
    port_store.add_manual_port(45010, "existing")
    before = (tmp_path / "port_light.json").read_text()
    generation = port_store.store_generation()

    def fail(data):
        raise port_store.StoreWriteError("disk full")

    monkeypatch.setattr(port_store, "_save", fail)
    with TestClient(main.app) as client:
        response = client.post("/api/reservations", json={"require_count": False, **{
            "start": 45000, "end": 45001, "count": 2, }}, headers={"Idempotency-Key": secrets.token_urlsafe(32)})
    assert response.status_code == 500
    assert (tmp_path / "port_light.json").read_text() == before
    assert port_store.store_generation() == generation
    assert [row["port"] for row in port_store.get_manual_ports()] == [45010]


def test_usage_history_failure_still_returns_durable_claim(monkeypatch):
    def fail(*args):
        raise sqlite3.OperationalError("locked")

    monkeypatch.setattr(agent_events, "record", fail)
    with TestClient(main.app) as client:
        reservation = claim(client)
        assert client.delete("/api/reservations/45000", headers={
            "X-Reservation-Token": reservation["token"],
        }).status_code == 200


@pytest.mark.parametrize("summary", [
    {},
    {"hidden_locked": True}, {"stale": True}, {"compose_incomplete": True},
    {"compose_truncated": True},
])
def test_incomplete_peer_prevents_all_scope_claim(monkeypatch, summary):
    monkeypatch.setattr(main.hosts, "list_public_peers", lambda: [{"name": "peer"}])
    monkeypatch.setattr(main.hosts, "fetch_peer_json", lambda *args: (
        200, {"ports": [], "summary": summary}, None))
    with TestClient(main.app) as client:
        response = client.post("/api/reservations", json={"require_count": False, **{"scope": "all"}}, headers={"Idempotency-Key": secrets.token_urlsafe(32)})
    assert response.status_code == 503
    assert port_store.get_manual_ports() == []


def test_large_valid_range_is_never_allocated(monkeypatch, compose_dir):
    from backend.compose_scanner import scan_compose_tree
    (compose_dir / 'compose.yaml').write_text('services:\n  demo:\n    ports: ["20000-20255:30000-30255"]\n')
    monkeypatch.setenv('COMPOSE_SCAN_DIR', str(compose_dir))
    monkeypatch.setattr(main, 'scan_compose_tree', scan_compose_tree)
    with TestClient(main.app) as client:
        summary = client.get('/api/ports').json()['summary']
        assert summary['scan_complete'] is True
        assert client.get('/api/ports/20255').json()['status'] == 'configured'
        assert client.get('/api/ports/suggest?start=20128&end=20256').json()['ports'] == [20256]


def test_limit_diagnostics_are_current_and_hidden_gate_safe(monkeypatch, compose_dir):
    from backend.compose_scanner import scan_compose_tree
    (compose_dir / 'compose.yaml').write_text('services:\n  demo:\n    ports: ["20000-24096:80"]\n')
    monkeypatch.setenv('COMPOSE_SCAN_DIR', str(compose_dir))
    monkeypatch.setattr(main, 'scan_compose_tree', scan_compose_tree)
    monkeypatch.setenv('HIDDEN_UNLOCK_PASSWORD', 'unlock')
    with TestClient(main.app) as client:
        assert 'compose_diagnostics' not in client.get('/api/ports').json()['summary']
        summary = client.get('/api/ports', headers={'X-Hidden-Unlock': 'unlock'}).json()['summary']
        assert summary['compose_diagnostics'] == [{'code': 'port_range', 'file': 'compose.yaml',
                                                   'range': '20000-24096', 'limit': 4096}]


def test_default_reservation_uses_unprivileged_floor_and_replays_cleanly(monkeypatch):
    headers = {"Idempotency-Key": secrets.token_urlsafe(32)}
    body = {"count": 2, "label": "app", "ttl": None}
    with TestClient(main.app) as client:
        first = client.post("/api/reservations", json=body, headers=headers)
        assert first.status_code == 200
        data = first.json()
        assert data["ports"] == [1024, 1025]
        assert data["reserved"] == [1024, 1025]
        assert data["range"] == {"start": 1024, "end": 9999}

        port_store._FILE_MEMO.clear()
        main._monitor.reset()
        monkeypatch.setattr(main, "_allocation_snapshot", lambda *a: pytest.fail("replay rescanned"))
        replay = client.post("/api/reservations", json=body, headers=headers)
        assert replay.status_code == 200
        assert replay.json() == data

        recovered = client.get("/api/reservations/request", headers=headers)
        assert recovered.status_code == 200
        assert recovered.json() == data


def test_e2e_mid_walk_compose_creation_blocks_suggest_and_reservation(monkeypatch, compose_dir):
    import os
    from backend import compose_scanner as cs

    cs.clear_cache()
    app_dir = compose_dir / "hass"
    app_dir.mkdir()

    created = {"done": False}
    real_record_dir = cs._record_dir

    def race_record_dir(path, *args, **kwargs):
        if not created["done"] and os.path.abspath(os.fspath(path)) == os.path.abspath(str(app_dir)):
            created["done"] = True
            (app_dir / "compose.yaml").write_text(
                "services:\n  hass:\n    ports: ['8123:80']\n", encoding="utf-8",
            )
        return real_record_dir(path, *args, **kwargs)

    monkeypatch.setattr(cs, "_record_dir", race_record_dir)
    monkeypatch.setenv("COMPOSE_SCAN_DIR", str(compose_dir))
    monkeypatch.setattr(main, "scan_compose_tree", cs.scan_compose_tree)

    with TestClient(main.app) as client:
        # Initial monitor scan hit the mid-walk creation; subsequent refresh must see 8123.
        main._monitor.refresh()
        assert client.get("/api/ports/8123").json()["status"] == "configured"
        suggest = client.get("/api/ports/suggest", params={"start": 8123, "end": 8123})
        assert suggest.status_code == 200
        assert suggest.json()["ports"] == []
        res = client.post(
            "/api/reservations",
            json={"count": 1, "start": 8123, "end": 8123},
            headers={"Idempotency-Key": secrets.token_urlsafe(32)},
        )
        assert res.status_code == 200
        assert res.json()["ports"] == []
        assert res.json()["reserved"] == []
    assert port_store.get_manual_ports() == []


def test_e2e_mid_scan_macvlan_transition_blocks_suggest_and_reservation(monkeypatch):
    from types import SimpleNamespace
    from docker.models.containers import ContainerCollection
    from backend import docker_scanner as ds

    cid = "mv111111111111222222222222"
    running_summary = {
        "Id": cid,
        "Names": ["/gateway"],
        "State": "running",
        "Status": "Up 1 minute",
        "Created": 1700000000,
        "Ports": [],
        "HostConfig": {"NetworkMode": "lan"},
        "NetworkSettings": {
            "Networks": {
                "lan": {"NetworkID": "net-lan", "IPAddress": "192.168.1.80", "GlobalIPv6Address": ""},
            },
        },
        "Labels": {},
    }
    exited_attrs = {
        "Id": cid,
        "Name": "/gateway",
        "State": {"Status": "exited", "Running": False, "Pid": 0},
        "Config": {"Image": "nginx:alpine", "Labels": {}, "ExposedPorts": {"8443/tcp": {}}, "Env": []},
        "HostConfig": {"NetworkMode": "lan", "PortBindings": {}},
        "NetworkSettings": {
            "Ports": {},
            "Networks": {
                "lan": {"NetworkID": "net-lan", "IPAddress": "", "GlobalIPv6Address": ""},
            },
        },
    }
    running_attrs = {
        "Id": cid,
        "Name": "/gateway",
        "State": {"Status": "running", "Running": True, "Pid": 4200},
        "Config": {"Image": "nginx:alpine", "Labels": {}, "ExposedPorts": {"8443/tcp": {}}, "Env": []},
        "HostConfig": {"NetworkMode": "lan", "PortBindings": {}},
        "NetworkSettings": {
            "Ports": {},
            "Networks": {
                "lan": {"NetworkID": "net-lan", "IPAddress": "192.168.1.80", "GlobalIPv6Address": ""},
            },
        },
    }
    calls = {"inspect": 0}

    class FakeLowLevelApi:
        def containers(self, **_kwargs):
            return [running_summary]

        def inspect_container(self, target_cid):
            assert target_cid == cid
            calls["inspect"] += 1
            return exited_attrs if calls["inspect"] == 1 else running_attrs

    class FakeNetworks:
        def get(self, _net_id):
            return SimpleNamespace(attrs={"Driver": "macvlan"})

    class FakeClient:
        def __init__(self):
            self.api = FakeLowLevelApi()
            self.containers = ContainerCollection(client=self)
            self.networks = FakeNetworks()

    monkeypatch.setattr(ds, "_INSPECT_CACHE", {})
    monkeypatch.setattr(ds, "_LAST_PUBLISH", {})
    monkeypatch.setattr(ds, "_NET_DRIVER", {})
    monkeypatch.setattr(ds, "_docker_client", lambda: FakeClient())
    monkeypatch.setattr(main, "scan_containers", ds.scan_containers)

    with TestClient(main.app) as client:
        # Startup scan hit running->exited inspect race and retried immediately on FIRST snapshot!
        assert calls["inspect"] == 2
        assert client.get("/api/ports/8443").json()["status"] == "used"
        suggest = client.get("/api/ports/suggest", params={"start": 8443, "end": 8443})
        assert suggest.status_code == 200
        assert suggest.json()["ports"] == []
        res = client.post(
            "/api/reservations",
            json={"count": 1, "start": 8443, "end": 8443},
            headers={"Idempotency-Key": secrets.token_urlsafe(32)},
        )
        assert res.status_code == 200
        assert res.json()["ports"] == []
        assert res.json()["reserved"] == []
    assert port_store.get_manual_ports() == []


@pytest.mark.parametrize("bad_kind", ["empty", "wrong_port"])
def test_e2e_docker_contradictory_inspect_fails_closed_on_first_snapshot(monkeypatch, bad_kind):
    from docker.models.containers import ContainerCollection
    from backend import docker_scanner as ds

    cid = "bad111111111111222222222222"
    summary = {
        "Id": cid,
        "Names": ["/api"],
        "State": "running",
        "Status": "Up 1 minute",
        "Created": 1700000000,
        "Ports": [{"IP": "0.0.0.0", "PrivatePort": 80, "PublicPort": 8443, "Type": "tcp"}],
        "HostConfig": {"NetworkMode": "bridge"},
        "NetworkSettings": {"Networks": {}},
        "Labels": {},
    }
    bad_attrs = {} if bad_kind == "empty" else {
        "Id": cid,
        "Name": "/api",
        "State": {"Status": "running", "Running": True, "Pid": 4201},
        "Config": {"Image": "nginx:alpine", "Labels": {}, "ExposedPorts": {}, "Env": []},
        "HostConfig": {
            "NetworkMode": "bridge",
            "PortBindings": {"80/tcp": [{"HostIp": "0.0.0.0", "HostPort": "8444"}]},
        },
        "NetworkSettings": {
            "Ports": {"80/tcp": [{"HostIp": "0.0.0.0", "HostPort": "8444"}]},
            "Networks": {},
        },
    }

    class FakeLowLevelApi:
        def containers(self, **_kwargs):
            return [summary]

        def inspect_container(self, target_cid):
            assert target_cid == cid
            return bad_attrs

    class FakeClient:
        def __init__(self):
            self.api = FakeLowLevelApi()
            self.containers = ContainerCollection(client=self)

    monkeypatch.setattr(ds, "_INSPECT_CACHE", {})
    monkeypatch.setattr(ds, "_LAST_PUBLISH", {})
    monkeypatch.setattr(ds, "_NET_DRIVER", {})
    monkeypatch.setattr(ds, "_docker_client", lambda: FakeClient())
    monkeypatch.setattr(main, "scan_containers", ds.scan_containers)

    with TestClient(main.app) as client:
        ports_body = client.get("/api/ports").json()
        assert ports_body["summary"]["scan_complete"] is False
        assert ports_body["summary"]["sources"]["docker"] == "failed"
        assert client.get("/api/ports/suggest", params={"start": 8443, "end": 8443}).status_code == 503
        res = client.post(
            "/api/reservations",
            json={"count": 1, "start": 8443, "end": 8443},
            headers={"Idempotency-Key": secrets.token_urlsafe(32)},
        )
        assert res.status_code == 503
    assert port_store.get_manual_ports() == []


def test_e2e_continuous_compose_churn_fails_closed_and_ignores_unrelated_noise(monkeypatch, compose_dir):
    import os
    from backend import compose_scanner as cs

    cs.clear_cache()
    app_dir = compose_dir / "churn"
    app_dir.mkdir()

    writes = {"n": 0, "mode": "compose"}
    real_record_dir = cs._record_dir

    def race_record_dir(path, *args, **kwargs):
        if os.path.abspath(os.fspath(path)) == os.path.abspath(str(app_dir)):
            if writes["mode"] == "compose" and writes["n"] < 3:
                writes["n"] += 1
                port = 8122 + writes["n"]  # 8123, 8124, 8125
                (app_dir / f"compose.p{port}.yaml").write_text(
                    f"services:\n  svc{port}:\n    ports: ['{port}:80']\n", encoding="utf-8",
                )
            elif writes["mode"] == "noise":
                writes["n"] += 1
                (app_dir / "noise.log").write_text(f"log-{writes['n']}\n", encoding="utf-8")
                (app_dir / "temp.tmp").write_text(f"tmp-{writes['n']}\n", encoding="utf-8")
        return real_record_dir(path, *args, **kwargs)

    monkeypatch.setattr(cs, "_record_dir", race_record_dir)
    monkeypatch.setenv("COMPOSE_SCAN_DIR", str(compose_dir))
    monkeypatch.setattr(main, "scan_compose_tree", cs.scan_compose_tree)

    with TestClient(main.app) as client:
        # All 3 retry attempts hit new Compose file creations -> must fail closed (503).
        ports_body = client.get("/api/ports").json()
        assert ports_body["summary"]["scan_complete"] is False
        assert ports_body["summary"]["sources"]["compose"] == "failed"
        assert client.get("/api/ports/suggest", params={"start": 8124, "end": 8125}).status_code == 503
        res = client.post(
            "/api/reservations",
            json={"count": 1, "start": 8124, "end": 8125},
            headers={"Idempotency-Key": secrets.token_urlsafe(32)},
        )
        assert res.status_code == 503

        # Switch to unrelated log/tmp file churn -> scan must stay complete and detect 8123..8125!
        writes["mode"] = "noise"
        main._monitor.refresh()
        healthy = client.get("/api/ports").json()
        assert healthy["summary"]["scan_complete"] is True
        assert healthy["summary"]["sources"]["compose"] == "ok"
        assert client.get("/api/ports/suggest", params={"start": 8123, "end": 8125}).json()["ports"] == []
    assert port_store.get_manual_ports() == []


def test_e2e_compose_subdir_eio_fails_closed_and_recovers_without_cache_clear(monkeypatch, compose_dir):
    import errno
    import os
    from backend import compose_scanner as cs

    cs.clear_cache()
    sub = compose_dir / "svc"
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
            if fault["active"] and os.path.abspath(self.path) == os.path.abspath(str(sub)):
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
    monkeypatch.setenv("COMPOSE_SCAN_DIR", str(compose_dir))
    monkeypatch.setattr(main, "scan_compose_tree", cs.scan_compose_tree)

    with TestClient(main.app) as client:
        body = client.get("/api/ports").json()
        assert body["summary"]["scan_complete"] is False
        assert body["summary"]["sources"]["compose"] == "failed"
        res_eio = client.post(
            "/api/reservations",
            json={"count": 1, "start": 8210, "end": 8210},
            headers={"Idempotency-Key": secrets.token_urlsafe(32)},
        )
        assert res_eio.status_code == 503

        # Heal EIO and refresh WITHOUT clearing caches: 8210 must be detected and blocked.
        fault["active"] = False
        main._monitor.refresh()
        healed = client.get("/api/ports").json()
        assert healed["summary"]["scan_complete"] is True
        assert client.get("/api/ports/8210").json()["status"] == "configured"
        res_ok = client.post(
            "/api/reservations",
            json={"count": 1, "start": 8210, "end": 8210},
            headers={"Idempotency-Key": secrets.token_urlsafe(32)},
        )
        assert res_ok.status_code == 200
        assert res_ok.json()["ports"] == []
    assert port_store.get_manual_ports() == []


def test_e2e_compose_ns_mode_eio_fails_closed_and_recovers_without_cache_clear(monkeypatch, compose_dir):
    import errno
    import os
    from backend import compose_scanner as cs

    cs.clear_cache()
    host_ns = compose_dir / "host_netns"
    host_ns.write_text("", encoding="utf-8")
    ns_target = compose_dir / "MyNet"
    os.symlink(host_ns, ns_target)
    stack_dir = compose_dir / "stacks"
    stack_dir.mkdir()
    (stack_dir / "compose.yaml").write_text(
        "services:\n"
        "  svc:\n"
        f"    network_mode: 'ns:{ns_target}'\n"
        "    expose:\n"
        "      - '8333'\n",
        encoding="utf-8",
    )

    real_stat = os.stat
    real_lstat = os.lstat
    fault = {"eio": True}

    def hooked_stat(path, *args, **kwargs):
        spath = os.fspath(path)
        if spath == "/proc/1/ns/net":
            return real_stat(host_ns, *args, **kwargs)
        if spath == str(ns_target) and fault["eio"]:
            raise OSError(errno.EIO, "I/O error")
        return real_stat(path, *args, **kwargs)

    def hooked_lstat(path, *args, **kwargs):
        spath = os.fspath(path)
        if spath == "/proc/1/ns/net":
            return real_lstat(host_ns, *args, **kwargs)
        return real_lstat(path, *args, **kwargs)

    monkeypatch.setattr(os, "stat", hooked_stat)
    monkeypatch.setattr(os, "lstat", hooked_lstat)
    monkeypatch.setenv("COMPOSE_SCAN_DIR", str(stack_dir))
    monkeypatch.setattr(main, "scan_compose_tree", cs.scan_compose_tree)

    with TestClient(main.app) as client:
        body = client.get("/api/ports").json()
        assert body["summary"]["scan_complete"] is False
        assert body["summary"]["sources"]["compose"] == "failed"
        res_eio = client.post(
            "/api/reservations",
            json={"count": 1, "start": 8333, "end": 8333},
            headers={"Idempotency-Key": secrets.token_urlsafe(32)},
        )
        assert res_eio.status_code == 503

        # Heal EIO and refresh WITHOUT clearing caches: 8333 must be detected and blocked.
        fault["eio"] = False
        main._monitor.refresh()
        healed = client.get("/api/ports").json()
        assert healed["summary"]["scan_complete"] is True
        assert client.get("/api/ports/8333").json()["status"] == "configured"
        res_ok = client.post(
            "/api/reservations",
            json={"count": 1, "start": 8333, "end": 8333},
            headers={"Idempotency-Key": secrets.token_urlsafe(32)},
        )
        assert res_ok.status_code == 200
        assert res_ok.json()["ports"] == []
    assert port_store.get_manual_ports() == []


def test_e2e_compose_ns_mode_target_change_blocks_suggest_and_reservation(monkeypatch, compose_dir):
    import os
    from backend import compose_scanner as cs

    cs.clear_cache()
    host_ns = compose_dir / "host_netns"
    host_ns.write_text("", encoding="utf-8")
    ns_target = compose_dir / "MyNet"
    stack_dir = compose_dir / "stacks"
    stack_dir.mkdir()
    (stack_dir / "compose.yaml").write_text(
        "services:\n"
        "  svc:\n"
        f"    network_mode: 'ns:{ns_target}'\n"
        "    expose:\n"
        "      - '8333'\n",
        encoding="utf-8",
    )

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
    monkeypatch.setenv("COMPOSE_SCAN_DIR", str(stack_dir))
    monkeypatch.setattr(main, "scan_compose_tree", cs.scan_compose_tree)

    with TestClient(main.app) as client:
        # Initial scan: ns_target does not exist -> 8333 is free and Compose scan is cached.
        assert client.get("/api/ports/suggest", params={"start": 8333, "end": 8333}).json()["ports"] == [8333]

        # Point ns_target to the host netns WITHOUT touching compose.yaml.
        os.symlink(host_ns, ns_target)
        main._monitor.refresh()

        assert client.get("/api/ports/8333").json()["status"] == "configured"
        suggest = client.get("/api/ports/suggest", params={"start": 8333, "end": 8333})
        assert suggest.status_code == 200
        assert suggest.json()["ports"] == []
        res = client.post(
            "/api/reservations",
            json={"count": 1, "start": 8333, "end": 8333},
            headers={"Idempotency-Key": secrets.token_urlsafe(32)},
        )
        assert res.status_code == 200
        assert res.json()["ports"] == []
        assert res.json()["reserved"] == []
    assert port_store.get_manual_ports() == []
