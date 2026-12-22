from __future__ import annotations

import secrets

import pytest
from fastapi.testclient import TestClient

from backend.main import app


@pytest.fixture(autouse=True)
def _env(monkeypatch, tmp_path):
    monkeypatch.setenv("PORT_LIGHT_DATA_DIR", str(tmp_path))
    monkeypatch.delenv("AUTH_USER", raising=False)
    monkeypatch.delenv("AUTH_PASSWORD", raising=False)
    import backend.main as main
    from backend.compose_scanner import ComposeScan

    main._monitor.reset()
    monkeypatch.setattr(main, "scan_containers", lambda: [])
    monkeypatch.setattr(main, "scan_listening_ports", lambda **_kw: [])
    monkeypatch.setattr(main, "scan_compose_tree", lambda *_a, **_k: ComposeScan())
    from backend import agent_events

    agent_events.reset()
    yield
    agent_events.reset()


def test_suggest_skips_taken_ports(monkeypatch):
    from backend import port_store

    port_store.add_manual_port(5000, "", "localhost")
    client = TestClient(app)
    res = client.get("/api/ports/suggest",
                     params={"count": 3, "start": 5000, "end": 5010})
    assert res.status_code == 200
    body = res.json()
    assert body["ports"] == [5001, 5002, 5003]
    assert body["reserved"] == []


def test_suggest_reserve_roundtrip():
    from backend import port_store

    client = TestClient(app)
    res = client.post("/api/reservations", json={"require_count": False, **{"count": 2, "start": 6000, "end": 6010,
                             "label": "preview"}}, headers={"Idempotency-Key": secrets.token_urlsafe(32)})
    body = res.json()
    assert body["reserved"] == [6000, 6001]
    stored = {m["port"]: m for m in port_store.get_manual_ports()}
    assert stored[6000]["label"] == "preview"

    # reserved ports disappear from later suggestions
    again = client.get("/api/ports/suggest",
                       params={"count": 2, "start": 6000, "end": 6010}).json()
    assert again["ports"] == [6002, 6003]


def test_suggest_can_require_the_whole_count_without_partial_reservation():
    from backend import port_store

    port_store.add_manual_port(6001, "occupied", "localhost")
    client = TestClient(app)
    res = client.post("/api/reservations", json={"require_count": False, **{
            "count": 2,
            "start": 6000,
            "end": 6001,
            "require_count": "true",
        }}, headers={"Idempotency-Key": secrets.token_urlsafe(32)})
    assert res.status_code == 200
    assert res.json()["ports"] == []
    assert port_store.get_manual_ports() == [
        {"port": 6001, "label": "occupied", "machine": "localhost"},
    ]


def test_suggest_validates_count():
    client = TestClient(app)
    assert client.get("/api/ports/suggest", params={"count": 65}).status_code == 422


def test_suggest_respects_basic_auth(monkeypatch):
    monkeypatch.setenv("AUTH_USER", "admin")
    monkeypatch.setenv("AUTH_PASSWORD", "s3cret")
    client = TestClient(app)
    assert client.get("/api/ports/suggest").status_code == 401
    ok = client.get("/api/ports/suggest", auth=("admin", "s3cret"))
    assert ok.status_code == 200


def test_scope_all_fetches_peers_concurrently_and_unions_occupancy(monkeypatch):
    import threading
    import backend.main as main
    from backend.compose_scanner import ComposeScan

    main._monitor.reset()
    monkeypatch.setattr(main, "scan_containers", lambda: [])
    monkeypatch.setattr(main, "scan_listening_ports", lambda **_kw: [])
    monkeypatch.setattr(main, "scan_compose_tree", lambda *_a, **_k: ComposeScan())

    monkeypatch.setattr(main.hosts, "list_public_peers", lambda: [
        {"name": "nas", "url": "http://10.0.0.2:2100", "port": 6000},
        {"name": "server", "url": "http://10.0.0.3:2100", "port": 6001},
    ])
    barrier = threading.Barrier(2)

    def fake_fetch(peer, path, query, if_none_match=None):
        assert path == "/api/ports"
        barrier.wait(timeout=2)
        return 200, {"ports": [
            {"port": peer["port"]},
        ], "summary": {"hidden_locked": False, "compose_incomplete": False,
                        "compose_truncated": False, "scan_complete": True}}, None

    monkeypatch.setattr(main.hosts, "fetch_peer_json", fake_fetch)

    client = TestClient(app)
    res = client.get("/api/ports/suggest",
                     params={"count": 3, "start": 6000, "end": 6010,
                             "scope": "all"})
    body = res.json()
    assert body["scope"] == "all:2/2"
    assert body["ports"] == [6002, 6003, 6004]


def test_scope_all_uses_stored_peer_credentials(monkeypatch):
    import backend.main as main

    public = {"id": "abcdef123456", "name": "nas", "has_auth": True}
    private = {**public, "url": "http://10.0.0.2:2100",
               "username": "admin", "password": "secret"}
    monkeypatch.setattr(main.hosts, "list_public_peers", lambda: [public])
    monkeypatch.setattr(main.hosts, "get_peer", lambda host_id: private)

    def fetch(peer, path, query, if_none_match=None):
        assert peer["password"] == "secret"
        return 200, {"ports": [], "summary": {
            "hidden_locked": False, "compose_incomplete": False,
            "compose_truncated": False, "scan_complete": True,
        }}, None

    monkeypatch.setattr(main.hosts, "fetch_peer_json", fetch)
    response = TestClient(app).get("/api/ports/suggest", params={"scope": "all"})
    assert response.status_code == 200
    assert response.json()["scope"] == "all:1/1"


def test_scope_all_refuses_dead_peer(monkeypatch):
    import backend.main as main
    from backend.compose_scanner import ComposeScan

    main._monitor.reset()
    monkeypatch.setattr(main, "scan_containers", lambda: [])
    monkeypatch.setattr(main, "scan_listening_ports", lambda **_kw: [])
    monkeypatch.setattr(main, "scan_compose_tree", lambda *_a, **_k: ComposeScan())
    monkeypatch.setattr(main.hosts, "list_public_peers",
                        lambda: [{"name": "dead", "url": "http://10.9.9.9:2100"}])
    monkeypatch.setattr(main.hosts, "fetch_peer_json",
                        lambda peer, path, query, if_none_match=None: (502, None, None))

    client = TestClient(app)
    res = client.get("/api/ports/suggest",
                     params={"count": 2, "start": 6100, "end": 6110,
                             "scope": "all"})
    assert res.status_code == 503


def test_agent_token_gate(monkeypatch):
    monkeypatch.setenv("AGENT_TOKEN", "tok-123")
    client = TestClient(app)
    missing = client.get("/api/ports/suggest")
    assert missing.status_code == 403
    wrong = client.get("/api/ports/suggest", headers={"X-Agent-Token": "nope"})
    assert wrong.status_code == 403
    ok = client.get("/api/ports/suggest", headers={"X-Agent-Token": "tok-123"})
    assert ok.status_code == 200
    # Basic Auth is independent; it never substitutes for the agent token.
    via_basic = client.get("/api/ports/suggest",
                           auth=("admin", ""))
    assert via_basic.status_code == 403


def test_suggest_records_event(monkeypatch):
    from backend import agent_events

    client = TestClient(app)
    res = client.get("/api/ports/suggest",
                     params={"count": 2, "start": 7000, "end": 7010})
    assert res.status_code == 200
    rows = agent_events.recent()
    assert len(rows) == 1
    assert rows[0]["count"] == 2
    assert rows[0]["scope"] == "self"
    assert rows[0]["leased"] is False


def test_suggest_records_lease_and_label(monkeypatch):
    from backend import agent_events

    client = TestClient(app)
    client.post("/api/reservations", json={"require_count": False, **{"count": 1, "start": 7100, "end": 7109,
                       "ttl": 3600, "label": "job"}}, headers={"Idempotency-Key": secrets.token_urlsafe(32)})
    row = agent_events.recent()[0]
    assert row["leased"] is True
    assert row["label"] == "job"


def test_suggest_token_failure_not_recorded(monkeypatch):
    from backend import agent_events

    monkeypatch.setenv("AGENT_TOKEN", "sekrit")
    client = TestClient(app)
    res = client.get("/api/ports/suggest",
                     params={"count": 1, "start": 7200, "end": 7209})
    assert res.status_code == 403
    assert agent_events.recent() == []


def test_suggest_self_scope_scans_local_snapshot_once(monkeypatch):
    import backend.main as main

    calls = 0
    real_scanned = main._scanned_ports

    def counted_scanned(*args, **kwargs):
        nonlocal calls
        calls += 1
        return real_scanned(*args, **kwargs)

    monkeypatch.setattr(main, "_scanned_ports", counted_scanned)
    client = TestClient(app)
    res = client.get("/api/ports/suggest", params={"count": 1, "start": 7300, "end": 7310})
    assert res.status_code == 200
    assert calls == 1


def test_suggest_and_reserve_reject_inverted_explicit_bounds(monkeypatch):
    from backend import port_store

    client = TestClient(app)
    assert client.get("/api/ports/suggest", params={"start": 20000}).status_code == 400
    assert client.get("/api/ports/suggest", params={"start": 200, "end": 100}).status_code == 400
    monkeypatch.setenv("PORT_RANGE_START", "100")
    assert client.get("/api/ports/suggest", params={"end": 50}).status_code == 400
    monkeypatch.delenv("PORT_RANGE_START")
    rejected = client.post(
        "/api/reservations",
        json={"start": 20000},
        headers={"Idempotency-Key": secrets.token_urlsafe(32)},
    )
    assert rejected.status_code == 400
    assert port_store.get_manual_ports() == []


@pytest.mark.parametrize(
    "range_start,range_end,start,end,expected",
    [
        (1, 9999, None, None, (1024, 9999)),
        (1, 9999, None, 2000, (1024, 2000)),
        (1, 9999, None, 1024, (1024, 1024)),
        (5000, 100, None, None, (1024, 5000)),
        (2000, 9999, None, None, (2000, 9999)),
        (1, 9999, 1, None, (1, 9999)),
        (1, 9999, 80, 90, (80, 90)),
        (1, 500, 80, None, (80, 500)),
    ],
)
def test_resolve_allocation_range_floor_and_bounds(range_start, range_end, start, end, expected):
    import backend.main as main

    values = {"port_range_start": range_start, "port_range_end": range_end}
    assert main._resolve_allocation_range(values, start, end) == expected


@pytest.mark.parametrize(
    "range_start,range_end,start,end",
    [
        (1, 9999, 20000, None),
        (100, 9999, None, 50),
        (1, 9999, 200, 100),
        (1, 9999, None, 1023),
        (1, 9999, None, 500),
        (1, 500, None, None),
        (500, 100, None, None),
    ],
)
def test_resolve_allocation_range_rejects_inverted_or_subfloor_bounds(range_start, range_end, start, end):
    from fastapi import HTTPException
    import backend.main as main

    values = {"port_range_start": range_start, "port_range_end": range_end}
    with pytest.raises(HTTPException) as exc:
        main._resolve_allocation_range(values, start, end)
    assert exc.value.status_code == 400


def test_suggest_default_floor_preserves_dashboard_and_explicit_overrides(monkeypatch):
    from backend import port_store

    client = TestClient(app)

    # Dashboard display/summary range stays 1-9999.
    summary = client.get("/api/ports").json()["summary"]
    assert summary["range_start"] == 1
    assert summary["range_end"] == 9999

    # Unconstrained suggest starts at 1024.
    default_res = client.get("/api/ports/suggest", params={"count": 2})
    assert default_res.status_code == 200
    assert default_res.json()["ports"] == [1024, 1025]
    assert default_res.json()["range"] == {"start": 1024, "end": 9999}

    # Sub-1024 upper bound without explicit start or rule is rejected with 400.
    sub_res = client.get("/api/ports/suggest", params={"count": 2, "end": 500})
    assert sub_res.status_code == 400
    sub_reserve = client.post(
        "/api/reservations",
        json={"count": 1, "end": 500},
        headers={"Idempotency-Key": secrets.token_urlsafe(32)},
    )
    assert sub_reserve.status_code == 400
    assert port_store.get_manual_ports() == []

    # Explicit start below 1024 is honored verbatim.
    explicit_one = client.get("/api/ports/suggest", params={"count": 2, "start": 1})
    assert explicit_one.status_code == 200
    assert explicit_one.json()["ports"] == [1, 2]
    assert explicit_one.json()["range"] == {"start": 1, "end": 9999}

    explicit_80 = client.get("/api/ports/suggest", params={"count": 1, "start": 80, "end": 90})
    assert explicit_80.status_code == 200
    assert explicit_80.json()["ports"] == [80]
    assert explicit_80.json()["range"] == {"start": 80, "end": 90}

    # Non-privileged ports such as 6000 and 6667 are never filtered out.
    for port in (6000, 6667):
        res = client.get("/api/ports/suggest", params={"start": port, "end": port})
        assert res.status_code == 200
        assert res.json()["ports"] == [port]

    # Explicit named rule covering < 1024 honors the rule bounds verbatim.
    port_store.set_port_rules([{"name": "privileged", "start": 80, "end": 2000, "projects": []}])
    rule_res = client.get("/api/ports/suggest", params={"rule": "privileged", "count": 2})
    assert rule_res.status_code == 200
    assert rule_res.json()["ports"] == [80, 81]
    assert rule_res.json()["range"] == {"start": 80, "end": 2000}

    # Configured PORT_RANGE_END < 1024 rejects unconstrained suggest/reserve,
    # while explicit start still allocates within (start, PORT_RANGE_END).
    monkeypatch.setenv("PORT_RANGE_END", "500")
    low_cfg = client.get("/api/ports/suggest", params={"count": 2})
    assert low_cfg.status_code == 400
    explicit_low_cfg = client.get("/api/ports/suggest", params={"count": 2, "start": 80})
    assert explicit_low_cfg.status_code == 200
    assert explicit_low_cfg.json()["ports"] == [80, 81]
    assert explicit_low_cfg.json()["range"] == {"start": 80, "end": 500}
