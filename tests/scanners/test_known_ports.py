from __future__ import annotations

import json
import os
import time

from backend.known_ports import KNOWN_PORTS, get_known_port


def test_known_ports_shape(monkeypatch, tmp_path):
    monkeypatch.setenv("CUSTOM_PORTS_FILE", str(tmp_path / "missing.json"))
    required = {"name", "description", "category", "is_access_port"}
    categories = {
        "system", "web", "database", "message", "proxy", "vpn",
        "selfhosted", "dev", "infra", "gaming",
    }
    for port, entry in KNOWN_PORTS.items():
        assert isinstance(port, int)
        assert 1 <= port <= 65535
        assert required <= set(entry)
        assert entry["category"] in categories
        assert isinstance(entry["is_access_port"], bool)
        assert entry["name"]


def test_homelab_defaults(monkeypatch, tmp_path):
    monkeypatch.setenv("CUSTOM_PORTS_FILE", str(tmp_path / "missing.json"))
    assert get_known_port(2100)["name"] == "Port-Light"
    assert get_known_port(8123)["name"] == "Home Assistant"
    assert get_known_port(32400)["name"] == "Plex"
    assert get_known_port(2283)["name"] == "Immich"
    assert get_known_port(9696)["name"] == "Prowlarr"
    assert get_known_port(81)["name"] == "NPM"
    assert get_known_port(7575)["name"] == "Homarr"
    assert get_known_port(9987)["name"] == "TeamSpeak"
    assert get_known_port(2379)["name"] == "etcd"
    assert get_known_port(8211)["name"] == "Palworld"
    assert get_known_port(8291)["name"] == "Winbox"
    assert get_known_port(41641)["name"] == "Tailscale"
    assert get_known_port(41641)["is_access_port"] is True
    assert get_known_port(162)["name"] == "SNMP trap"
    assert get_known_port(51413)["is_access_port"] is False
    assert get_known_port(22)["is_access_port"] is True
    assert get_known_port(5432)["is_access_port"] is False
    assert get_known_port(3260)["name"] == "iSCSI"
    assert get_known_port(16686)["name"] == "Jaeger"
    assert get_known_port(5060)["name"] == "SIP"
    assert get_known_port(1984)["name"] == "Changedetection"
    assert get_known_port(9091)["name"] == "Transmission"
    assert get_known_port(9091)["is_access_port"] is True
    assert get_known_port(5678)["name"] == "n8n"
    assert get_known_port(8006)["name"] == "Proxmox"
    assert get_known_port(51821)["name"] == "wg-easy"
    assert get_known_port(8971)["name"] == "Frigate"
    assert get_known_port(1411) == {
        "name": "Pocket ID",
        "description": "Pocket ID passkey / OIDC provider",
        "category": "selfhosted",
        "is_access_port": True,
    }
    assert get_known_port(3012) == {
        "name": "Vaultwarden WS",
        "description": "Vaultwarden legacy WebSocket (<1.31)",
        "category": "selfhosted",
        "is_access_port": False,
    }
    assert get_known_port(8007) == {
        "name": "Proxmox PBS",
        "description": "Proxmox Backup Server web UI",
        "category": "infra",
        "is_access_port": True,
    }
    assert get_known_port(8090) == {
        "name": "Beszel",
        "description": "Beszel server monitoring hub",
        "category": "selfhosted",
        "is_access_port": True,
    }
    assert get_known_port(9120) == {
        "name": "Komodo",
        "description": "Komodo deployment manager",
        "category": "selfhosted",
        "is_access_port": True,
    }
    assert get_known_port(9925) == {
        "name": "Mealie",
        "description": "Mealie recipe manager",
        "category": "selfhosted",
        "is_access_port": True,
    }
    assert get_known_port(51515) == {
        "name": "Kopia",
        "description": "Kopia backup server UI",
        "category": "selfhosted",
        "is_access_port": True,
    }
    assert get_known_port(61208) == {
        "name": "Glances",
        "description": "Glances system monitor",
        "category": "infra",
        "is_access_port": True,
    }
    from backend.classification import collect_urls
    auto_opts = {"guess_urls": True, "url_host": "192.0.2.81", "url_scheme": "auto"}
    assert collect_urls(8006, ["0.0.0.0"], [], get_known_port(8006), auto_opts) == [
        "https://192.0.2.81:8006",
    ]
    assert collect_urls(8007, ["0.0.0.0"], [], get_known_port(8007), auto_opts) == [
        "https://192.0.2.81:8007",
    ]
    assert collect_urls(3012, ["0.0.0.0"], [], get_known_port(3012), auto_opts) == []
    for port in (1411, 8090, 9120, 9925, 51515, 61208):
        assert collect_urls(port, ["0.0.0.0"], [], get_known_port(port), auto_opts) == [
            f"http://192.0.2.81:{port}",
        ]
    assert get_known_port(1) is None


def test_custom_ports_override(tmp_path, monkeypatch):
    path = tmp_path / "custom_ports.json"
    path.write_text(json.dumps({
        "22": {
            "name": "Jump host",
            "description": "override",
            "category": "system",
            "is_access_port": True,
        },
        "4242": {
            "name": "Lab",
            "description": "custom",
            "category": "dev",
            "is_access_port": True,
        },
    }))
    monkeypatch.setenv("CUSTOM_PORTS_FILE", str(path))
    assert get_known_port(22)["name"] == "Jump host"
    assert get_known_port(4242)["name"] == "Lab"
    path.write_text(json.dumps({
        "4242": {
            "name": "Lab 2",
            "description": "custom",
            "category": "dev",
            "is_access_port": True,
        },
    }))
    os.utime(path, (time.time() + 5, time.time() + 5))
    assert get_known_port(4242)["name"] == "Lab 2"


def test_custom_ports_skips_non_objects(tmp_path, monkeypatch):
    path = tmp_path / "custom_ports.json"
    path.write_text(json.dumps({
        "22": "not-an-object",
        "4242": {
            "name": "Lab",
            "description": "custom",
            "category": "dev",
            "is_access_port": True,
        },
    }))
    monkeypatch.setenv("CUSTOM_PORTS_FILE", str(path))
    assert get_known_port(22)["name"] == "SSH"
    assert get_known_port(4242)["name"] == "Lab"


def test_custom_ports_coerces_access_flag(tmp_path, monkeypatch):
    path = tmp_path / "custom_ports.json"
    path.write_text(json.dumps({
        "22": {
            "name": "Jump",
            "description": "override",
            "category": "system",
            "is_access_port": "false",
        },
        "4242": {
            "name": "Lab",
            "description": "custom",
            "category": "dev",
            "is_access_port": "true",
        },
    }))
    monkeypatch.setenv("CUSTOM_PORTS_FILE", str(path))
    assert get_known_port(22)["is_access_port"] is False
    assert get_known_port(4242)["is_access_port"] is True


def test_custom_ports_loads_from_data_dir_and_caches_missing_state(tmp_path, monkeypatch):
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    monkeypatch.setenv("PORT_LIGHT_DATA_DIR", str(data_dir))
    custom_path = data_dir / "custom_ports.json"
    monkeypatch.setenv("CUSTOM_PORTS_FILE", str(custom_path))

    assert get_known_port(4242) is None
    assert get_known_port(4242) is None

    custom_path.write_text(json.dumps({
        "4242": {
            "name": "Custom Service",
            "description": "Inside data directory",
            "category": "selfhosted",
            "is_access_port": True,
        },
    }), encoding="utf-8")
    entry = get_known_port(4242)
    assert entry is not None and entry["name"] == "Custom Service"

    custom_path.unlink()
    assert get_known_port(4242) is None


def test_custom_ports_ignores_oversized_device_and_fifo_targets(tmp_path, monkeypatch):
    oversized = tmp_path / "huge.json"
    oversized.write_text(
        '{"4242": {"name": "Big", "note": "' + ("a" * (512 * 1024 + 64)) + '"}}',
        encoding="utf-8",
    )
    monkeypatch.setenv("CUSTOM_PORTS_FILE", str(oversized))
    assert get_known_port(4242) is None
    assert get_known_port(22)["name"] == "SSH"

    monkeypatch.setenv("CUSTOM_PORTS_FILE", "/dev/null")
    assert get_known_port(22)["name"] == "SSH"

    if hasattr(os, "mkfifo"):
        fifo = tmp_path / "ports.fifo"
        try:
            os.mkfifo(fifo)
        except OSError:
            return
        monkeypatch.setenv("CUSTOM_PORTS_FILE", str(fifo))
        assert get_known_port(22)["name"] == "SSH"
