"""First-run checks never load the user's agents or configuration."""
import json
import shutil
import socket
import sys

import pytest

import demo
import quickstart
from core.agent_admin import PRESETS


def test_first_real_launch_is_empty_and_preserves_existing_settings(tmp_path):
    shutil.copyfile(quickstart.ROOT / "config.example.json", tmp_path / "config.example.json")
    assert quickstart.prepare_real(tmp_path)
    config = tmp_path / "config.json"
    data = json.loads(config.read_text(encoding="utf-8"))
    assert data["agents"] == []
    assert (tmp_path / data["cwd"]).is_dir()
    assert not data["bench"]["enabled"]
    assert not data["agent_memory"]["auto_promote"]
    assert data["policy"]["default_action"] == "escalate"
    config.write_text("hand-edited", encoding="utf-8")
    assert not quickstart.prepare_real(tmp_path)
    assert config.read_text(encoding="utf-8") == "hand-edited"


def test_demo_keeps_real_room_isolated(tmp_path):
    demo.prepare(tmp_path)
    data = json.loads((tmp_path / "config.json").read_text(encoding="utf-8"))
    assert {item["id"] for item in data["agents"]} == {"plan", "review"}
    for agent in data["agents"]:
        assert agent["cmd"][0] == sys.executable
        assert str(tmp_path / "demo.py") in agent["cmd"]
        assert agent["permission"] == "deny"
    page = (tmp_path / "web/index.html").read_text(encoding="utf-8")
    assert 'data-demo="true"' in page
    assert "p14-agents-media.js" not in page
    assert all((tmp_path / "web" / name).is_file() for name in ("history.js", "welcome.js"))


def test_busy_port_selects_free_loopback_socket():
    with socket.socket() as occupied:
        occupied.bind(("127.0.0.1", 0))
        occupied.listen()
        port = occupied.getsockname()[1]
        with quickstart.bind_local(port) as alternate:
            host, bound = alternate.getsockname()
            assert host == "127.0.0.1"
            assert bound and bound != port


def test_exclusive_start_releases_lock_on_error(tmp_path):
    with pytest.raises(RuntimeError):
        with quickstart.exclusive_room(tmp_path):
            with pytest.raises(SystemExit):
                with quickstart.exclusive_room(tmp_path):
                    pytest.fail("Duplicate real room was allowed")
            raise RuntimeError("simulated startup failure")
    with quickstart.exclusive_room(tmp_path):
        pass


def test_common_presets_match_example():
    cfg = json.loads((quickstart.ROOT / "config.example.json").read_text(encoding="utf-8"))
    presets = {p["id"]: p["cmd"] for p in PRESETS}
    assert len(presets) == len(PRESETS)
    for agent in cfg["agents"]:
        assert presets[agent["id"]] == agent["cmd"]
