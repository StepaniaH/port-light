from fastapi.testclient import TestClient

from backend import main, port_store
from backend.compose_scanner import ComposePort, ComposeScan
from backend.docker_scanner import ContainerInfo
from backend.models import PortMapping
from backend.port_scanner import ListeningPort


def test_port_observation_preserves_protocols_without_exposing_raw_details(empty_scan, monkeypatch):
    monkeypatch.setattr(main, "scan_listening_ports", lambda **_kw: [ListeningPort(
        port=4317, protocol="tcp", ip="127.0.0.1", process_name="private-process", pid=999,
    )])
    monkeypatch.setattr(main, "scan_containers", lambda: [ContainerInfo(
        name="private-container", status="running", image="private/image", ports=[
            PortMapping(host_port=4317, container_port=4317, protocol="tcp", host_ip="0.0.0.0"),
        ],
    )])
    monkeypatch.setattr(main, "scan_compose_tree", lambda *_a, **_kw: ComposeScan(ports=[ComposePort(
        port=4317, compose_file="/private/compose.yml", project_dir="private-project",
        service_name="private-service", protocol="udp", host_ip="::1",
    )]))
    with TestClient(main.app) as client:
        response = client.get("/api/observations/ports/4317")
        assert response.status_code == 200
        body = response.json()
        assert body["schema_version"] == 1
        assert body["requires_hidden_access"] is False
        assert body["scan"]["complete"] is True
        assert body["current"]["overall_status"] == "used"
        entries = {entry["protocol"]: entry for entry in body["current"]["entries"]}
        assert entries["tcp"]["status"] == "used"
        assert entries["tcp"]["docker_mapped"] is True
        assert entries["udp"]["status"] == "configured"
        assert entries["udp"]["compose_declared"] is True
        assert {binding["scope"] for binding in entries["tcp"]["bind"]} == {
            "all_interfaces", "loopback",
        }
        assert "private" not in response.text
        assert client.get("/api/observations/ports/4317", params={"protocol": "tcp"}).json()["current"]["entries"] == [entries["tcp"]]
        assert client.get("/api/meta").json()["capabilities"]["port_observation"] == 1


def test_port_observation_withholds_hidden_ports_and_sanitizes_manual_labels(empty_scan, monkeypatch):
    monkeypatch.setenv("HIDDEN_UNLOCK_PASSWORD", "unlock-me")
    port_store.add_manual_port(8096, "private-label")
    port_store.add_hidden_port(8096)
    with TestClient(main.app) as client:
        assert client.get("/api/observations/ports/8096", params={"include_hidden": True}).status_code == 404
        response = client.get(
            "/api/observations/ports/8096",
            params={"include_hidden": True},
            headers={"X-Hidden-Unlock": "unlock-me"},
        )
        assert response.status_code == 200
        assert response.json()["requires_hidden_access"] is True
        assert response.json()["current"]["overall_status"] == "configured"
        assert "private-label" not in response.text


def test_hidden_observation_events_do_not_reappear_after_unhide(empty_scan, monkeypatch):
    monkeypatch.setenv("HIDDEN_UNLOCK_PASSWORD", "unlock-me")
    with TestClient(main.app) as client:
        port_store.add_manual_port(8097, "private-label")
        port_store.add_hidden_port(8097)
        main._monitor.state_changed()
        assert main._monitor.observation_events(8097, allow_hidden=False) == []
        assert main._monitor.observation_events(8097, allow_hidden=True)
        client.delete("/api/hidden/8097", headers={"X-Hidden-Unlock": "unlock-me"})
        body = client.get("/api/observations/ports/8097").json()
        assert body["events"] == []


def test_incomplete_scan_returns_facts_with_explicit_limits(empty_scan, monkeypatch):
    def unavailable():
        raise RuntimeError("scanner unavailable")

    monkeypatch.setattr(main, "scan_containers", unavailable)
    with TestClient(main.app) as client:
        response = client.get("/api/observations/ports/4317", params={"protocol": "tcp"})
        assert response.status_code == 200
        body = response.json()
        assert body["scan"]["complete"] is False
        assert body["current"]["entries"][0]["status"] == "unknown"
        assert "scan_incomplete" in body["limitations"]


def test_observation_events_keep_a_complete_baseline(empty_scan, monkeypatch):
    listening = [ListeningPort(port=4317, protocol="tcp", ip="127.0.0.1")]
    monkeypatch.setattr(main, "scan_listening_ports", lambda **_kw: listening)
    with TestClient(main.app) as client:
        initial = client.get("/api/observations/ports/4317").json()
        listening[:] = [ListeningPort(port=4317, protocol="tcp", ip="0.0.0.0")]
        main._monitor.refresh()
        body = client.get("/api/observations/ports/4317").json()
        event = next(event for event in body["events"] if event["kind"] == "bind_scope_changed")
        assert event["before"]["bind_scope"] == "localhost"
        assert event["after"]["bind_scope"] == "public"
        assert event["evidence_refs"] == [f"{body['capture_id']}:port:4317"]
        assert set(event["evidence_refs"]) <= {ref["id"] for ref in body["evidence_refs"]}
        assert initial["capture_id"] != body["capture_id"]


def test_observation_events_survive_in_memory_event_reset(empty_scan, monkeypatch):
    from backend import history

    monkeypatch.setenv("HISTORY_RETENTION_DAYS", "7")
    listening = [ListeningPort(port=4318, protocol="tcp", ip="127.0.0.1")]
    monkeypatch.setattr(main, "scan_listening_ports", lambda **_kw: listening)
    with TestClient(main.app) as client:
        client.get("/api/observations/ports/4318")
        listening[:] = [ListeningPort(port=4318, protocol="tcp", ip="0.0.0.0")]
        main._monitor.refresh()
        main._monitor._observe_pending()
        main._monitor._observation_events.clear()
        history.reset()

        body = client.get("/api/observations/ports/4318").json()
        event = next(event for event in body["events"] if event["kind"] == "bind_scope_changed")
        assert event["evidence_refs"] == [f"history:{event['event_id']}"]
        assert event["event_id"] in {ref["id"].removeprefix("history:") for ref in body["evidence_refs"]}


def test_host_netns_container_observation_tracks_active_protocol_without_expose_leak(
    empty_scan, monkeypatch,
):
    monkeypatch.setattr(main, "scan_listening_ports", lambda **_kw: [
        ListeningPort(port=5353, protocol="udp", ip="127.0.0.1", pid=420, inode=9001),
    ])
    monkeypatch.setattr(main, "scan_containers", lambda: [ContainerInfo(
        name="host-dns",
        container_id="cid-host-dns-01",
        status="running",
        image="example.invalid/dns:latest",
        network_mode="host",
        pid=400,
        pids={400, 420},
        socket_inodes={9001},
        ports=[
            PortMapping(host_port=5353, host_ip="0.0.0.0", container_port=5353, protocol="udp", source="expose"),
            PortMapping(host_port=5353, host_ip="0.0.0.0", container_port=5353, protocol="tcp", source="expose"),
        ],
    )])
    with TestClient(main.app) as client:
        res = client.get("/api/observations/ports/5353")
        assert res.status_code == 200
        entries = {e["protocol"]: e for e in res.json()["current"]["entries"]}
        assert entries["udp"]["status"] == "used"
        assert entries["udp"]["listening"] is True
        assert entries["udp"]["docker_mapped"] is True
        assert entries["udp"]["docker_live"] is True
        assert entries["udp"]["bind"] == [
            {"family": "ipv4", "scope": "loopback", "source": "docker"},
            {"family": "ipv4", "scope": "loopback", "source": "listen"},
        ]
        assert entries["tcp"]["status"] == "configured"
        assert entries["tcp"]["listening"] is False
        assert entries["tcp"]["docker_mapped"] is False
        assert entries["tcp"]["docker_live"] is False
        assert entries["tcp"]["bind"] == []


def test_observation_intra_project_and_family_aware_compose_conflicts(empty_scan, monkeypatch):
    monkeypatch.setattr(main, "scan_compose_tree", lambda *_a, **_kw: ComposeScan(ports=[
        ComposePort(8080, "stack/compose.yml", "stack", "web", protocol="tcp", host_ip="0.0.0.0"),
        ComposePort(8080, "stack/compose.yml", "stack", "admin", protocol="tcp", host_ip="127.0.0.1"),
        ComposePort(8081, "stack/compose.yml", "stack", "v4", protocol="tcp", host_ip="0.0.0.0"),
        ComposePort(8081, "stack/compose.yml", "stack", "v6", protocol="tcp", host_ip="::1"),
    ]))
    with TestClient(main.app) as client:
        conflict_entry = client.get("/api/observations/ports/8080", params={"protocol": "tcp"}).json()["current"]["entries"][0]
        disjoint_entry = client.get("/api/observations/ports/8081", params={"protocol": "tcp"}).json()["current"]["entries"][0]
        assert conflict_entry["compose_conflict"] is True
        assert disjoint_entry["compose_conflict"] is False


def test_observation_respects_macvlan_compose_isolation(empty_scan, monkeypatch):
    monkeypatch.setattr(main, "scan_compose_tree", lambda *_a, **_kw: ComposeScan(ports=[
        ComposePort(80, "proxy/compose.yml", "proxy", "nginx", protocol="tcp", host_ip="0.0.0.0", mapping_source="ports"),
        ComposePort(80, "dns/compose.yml", "dns", "pihole", protocol="tcp", host_ip="192.168.1.250", mapping_source="lan"),
        ComposePort(53, "dns1/compose.yml", "dns1", "a", protocol="udp", host_ip="192.168.1.250", mapping_source="lan"),
        ComposePort(53, "dns2/compose.yml", "dns2", "b", protocol="udp", host_ip="192.168.1.250", mapping_source="lan"),
    ]))
    with TestClient(main.app) as client:
        isolated = client.get("/api/observations/ports/80", params={"protocol": "tcp"}).json()["current"]["entries"][0]
        colliding = client.get("/api/observations/ports/53", params={"protocol": "udp"}).json()["current"]["entries"][0]
        assert isolated["compose_conflict"] is False
        assert colliding["compose_conflict"] is True


def test_single_port_observation_ignores_lower_active_ports_and_respects_protocol(empty_scan, monkeypatch):
    monkeypatch.setattr(main, "scan_listening_ports", lambda **_kw: [
        ListeningPort(port=22, protocol="tcp", ip="0.0.0.0", process_name="sshd", pid=100),
        ListeningPort(port=8082, protocol="tcp", ip="127.0.0.1", process_name="api", pid=200),
    ])
    monkeypatch.setattr(main, "scan_compose_tree", lambda *_a, **_kw: ComposeScan(ports=[
        ComposePort(8081, "stack/compose.yml", "stack", "dns", protocol="udp", host_ip="0.0.0.0"),
        ComposePort(8082, "stack/compose.yml", "stack", "api", protocol="udp", host_ip="127.0.0.1"),
    ]))
    with TestClient(main.app) as client:
        free_body = client.get("/api/observations/ports/8080").json()
        assert free_body["current"]["overall_status"] == "free"
        assert {entry["status"] for entry in free_body["current"]["entries"]} == {"free"}

        cfg_all = client.get("/api/observations/ports/8081").json()
        assert cfg_all["current"]["overall_status"] == "configured"
        cfg_tcp = client.get("/api/observations/ports/8081", params={"protocol": "tcp"}).json()
        assert cfg_tcp["current"]["overall_status"] == "free"
        cfg_udp = client.get("/api/observations/ports/8081", params={"protocol": "udp"}).json()
        assert cfg_udp["current"]["overall_status"] == "configured"

        mixed_all = client.get("/api/observations/ports/8082").json()
        assert mixed_all["current"]["overall_status"] == "used"
        mixed_tcp = client.get("/api/observations/ports/8082", params={"protocol": "tcp"}).json()
        assert mixed_tcp["current"]["overall_status"] == "used"
        mixed_udp = client.get("/api/observations/ports/8082", params={"protocol": "udp"}).json()
        assert mixed_udp["current"]["overall_status"] == "configured"

        def fail_docker():
            raise RuntimeError("docker unavailable")

        monkeypatch.setattr(main, "scan_containers", fail_docker)
        main._monitor.refresh()
        incomplete_free = client.get("/api/observations/ports/8080").json()
        assert incomplete_free["current"]["overall_status"] == "unknown"


def test_observation_non_localhost_manual_does_not_mask_localhost_reservation():
    from backend import port_observations

    local_res = {"port": 8090, "label": "agent", "machine": "localhost", "is_reservation": True}
    remote_plain = {"port": 8090, "label": "spoof", "machine": "other-box", "is_reservation": False}
    for manuals in ([local_res, remote_plain], [remote_plain, local_res]):
        snap = {
            "listening": [],
            "containers": [],
            "compose_scan": ComposeScan(),
            "user_state": (manuals, []),
            "scan_complete": True,
            "sources": {"listen": "ok", "docker": "ok", "compose": "ok"},
            "capture_id": "obs-test-1",
            "captured_at": 1_700_000_000,
        }
        assert port_observations._manual(snap, 8090) == local_res
        obs = port_observations.build_port_observation(
            snap=snap,
            values={},
            port=8090,
            protocol="tcp",
            show_hidden=False,
            core_version="0.9.0",
            monitor_status={"ready": True, "stale": False},
            events=[],
        )
        assert obs["current"]["overall_status"] == "configured"
        assert obs["current"]["entries"][0]["manual"] is True
        assert obs["current"]["entries"][0]["reservation"] is True
