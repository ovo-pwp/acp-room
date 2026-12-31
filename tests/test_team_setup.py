"""批量接入走真实 Room 和临时配置。所有客户端均在内存中模拟。"""
import asyncio
import json

import pytest

from core import agent, agent_admin as admin
from core.policy import Policy
from room import Room


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(Policy, "ROOM_CONFIG", tmp_path / "config.json")
    monkeypatch.setattr(admin, "CONFIG", tmp_path / "unrelated.json")

    async def no_process(*args, **kwargs):
        pytest.fail("测试不能启动外部客户端")

    monkeypatch.setattr(asyncio, "create_subprocess_exec", no_process)


def make_room(root, channel=None, **config):
    cfg = {"agents": [], "home": str(root), "skills": {"enabled": False},
           "policy": {"default_action": "escalate"}, **config}
    (root / "config.json").write_text(json.dumps(cfg), encoding="utf-8-sig")
    return Room(root, channel)


def test_preset_choices_detect_adapters_without_running_npx(monkeypatch):
    bins = {"npx", "gemini"}
    monkeypatch.setattr(admin.shutil, "which", lambda name: name if name in bins else None)
    presets = {p["id"]: p for p in admin.preset_choices()}
    assert presets["gemini"]["installed"] and not presets["gemini"]["via_npx"]
    assert not presets["codex"]["installed"] and presets["codex"]["via_npx"]
    assert not presets["kimi"]["installed"] and not presets["kimi"]["via_npx"]
    bins.update({"codex-acp", "opencode"})
    local = {p["id"]: p for p in admin.preset_choices()}
    assert local["codex"]["installed"] and local["codex"]["cmd"] == ["codex-acp"]
    assert local["opencode"]["cmd"] == ["opencode", "acp"]
    assert presets["codex"]["cmd"][0] == "npx"


def test_real_handshake_and_hot_join_use_the_selected_directory(tmp_path, monkeypatch, capsys):
    room = make_room(tmp_path, idle_timeout=37)
    folder = tmp_path / "工作 目录"
    folder.mkdir()
    starts, sessions = [], []

    class Process:
        def __init__(self):
            self.stdout = asyncio.StreamReader()
            self.stderr = asyncio.StreamReader()
            self.stdin = self
            self.returncode = None

        def write(self, data):
            msg = json.loads(data)
            if msg["method"] == "initialize":
                result = {"protocolVersion": 1}
            else:
                assert msg["method"] == "session/new"
                sessions.append(msg["params"]["cwd"])
                result = {"sessionId": f"session{len(sessions)}"}
            self.stdout.feed_data((json.dumps({"id": msg["id"], "result": result}) + "\n").encode())

        async def drain(self):
            await asyncio.sleep(0)

        def close(self):
            self.returncode = 0

        async def wait(self):
            return self.returncode

    async def spawn(*args, **kwargs):
        starts.append(kwargs["cwd"])
        return Process()

    monkeypatch.setattr(agent, "resolve_cmd", lambda cmd: cmd)
    monkeypatch.setattr(asyncio, "create_subprocess_exec", spawn)
    items = [{"id": aid, "cmd": ["stub", "--key", "sk-private"], "role": aid}
             for aid in ("build", "review")]

    async def exercise():
        try:
            assert admin.can_set_cwd(room)
            reply = await admin.add_team(room, items, str(folder))
            assert reply["ok"] and reply["cwd"] == str(folder)
            await asyncio.wait_for(asyncio.gather(*room._connections.values()), 2)
            assert list(room.agents) == ["build", "review"]
            assert all(a.alive and a.cfg.cwd == str(folder) for a in room.agents.values())
            assert all(a.cfg.idle_timeout == 37 for a in room.agents.values())
            assert room.snapshot()["cwd"] == room.cwd == str(folder)
            assert room.snapshot()["channels"][0]["roster"] == ["build", "review"]
            assert not admin.can_set_cwd(room)
            retry = await admin.add_team(room, [{"id": "BUILD", "cmd": "changed"}])
            assert not retry["ok"] and room.specs["build"].cmd == items[0]["cmd"]
            assert starts == sessions == [str(folder)] * 4  # 两次探活 + 两个正式连接
        finally:
            await room.close()

    asyncio.run(exercise())
    saved = json.loads((tmp_path / "config.json").read_text(encoding="utf-8"))
    assert saved["cwd"] == str(folder)
    restored = Room(tmp_path)
    assert all(a.cfg.idle_timeout == 37 for a in restored.agents.values())
    asyncio.run(restored.close())
    assert all(a["permission"] == "ask" for a in saved["agents"])
    assert not admin.CONFIG.exists()
    logs = capsys.readouterr().err
    assert "sk-private" not in logs and str(folder) not in logs


def test_partial_success_one_write_and_scoped_roster_survive_restart(tmp_path, monkeypatch):
    other = {"id": "other", "agents": ["old"], "instructions": "保留"}
    old = {"id": "old", "cmd": ["keep"], "env": {"TOKEN": "secret"}}
    disabled = {"id": "off", "cmd": ["off"], "enabled": False}
    room = make_room(tmp_path, "work", cwd=".", agents=[old, disabled],
                     channels=[other, {"id": "work", "agents": ["build"]}])
    folder = tmp_path / "project"
    folder.mkdir()
    monkeypatch.setattr(room, "connect_background", lambda aid: None)
    assert admin.existing_ids(room) == ["old", "off"]
    assert admin.can_set_cwd(room)
    writes, calls, running = [], [], set()
    save = admin.write_config

    def write(cfg, path):
        writes.append(path)
        save(cfg, path)

    async def probe(cmd, cwd):
        assert cwd == str(folder)
        running.add(asyncio.current_task())
        calls.append(len(running))
        await asyncio.sleep(0)
        running.remove(asyncio.current_task())
        if cmd[0] == "auth":
            return {"ok": False, "error": "401 token=secret"}
        if cmd[0] == "broken":
            raise RuntimeError("secret")
        return {"ok": True}

    monkeypatch.setattr(admin, "write_config", write)
    monkeypatch.setattr(admin, "probe", probe)
    items = [{"id": "build", "cmd": "stub acp", "role": "开发", "cwd": "忽略"},
             {"id": "broken", "cmd": "broken"}, {"id": "auth", "cmd": "auth"},
             {"id": "review", "cmd": "stub acp", "permission": "deny"},
             {"id": "OLD", "cmd": "bad"}, {"id": "off", "cmd": "bad"}]
    reply = asyncio.run(admin.add_team(room, items, str(folder)))
    assert reply["ok"] and [r["ok"] for r in reply["results"]] == [True, False, False, True, False, False]
    assert "认证" in reply["results"][2]["error"] and "secret" not in str(reply)
    assert 1 < max(calls) <= 3 and len(calls) == 4
    assert writes == [tmp_path / "config.json"]
    cfg = json.loads(writes[0].read_text(encoding="utf-8"))
    assert cfg["agents"][:2] == [old, disabled] and cfg["channels"][0] == other
    assert cfg["cwd"] == "." and cfg["policy"] == {"default_action": "escalate"}
    assert cfg["channels"][1]["agents"] == ["build", "review"]
    assert "cwd" not in cfg["agents"][2]
    for current in (room, Room(tmp_path, "work")):
        assert current.cwd == str(folder) and not current.channel_missing
        assert current.snapshot()["cwd"] == str(folder)
        assert current.snapshot()["channels"][1]["roster"] == ["build", "review"]
        assert current.order == ["build", "review"]
        assert current.specs["build"].role == "开发" and current.specs["review"].permission == "deny"
        assert all(a.cwd == str(folder) for a in current.specs.values())
        assert admin.existing_ids(current) == ["old", "off", "build", "review"]
        asyncio.run(current.close())


def test_invalid_members_and_directories_never_probe_or_mutate(tmp_path, monkeypatch):
    room = make_room(tmp_path)
    path = tmp_path / "config.json"
    original = path.read_bytes()

    async def forbidden(*args):
        pytest.fail("无效成员或目录不能触发探活")

    monkeypatch.setattr(admin, "probe", forbidden)
    invalid = ["human", "system", "room", "arbiter", "all", "test", "TEST", "bad id"]
    items = [{"id": aid, "cmd": "stub"} for aid in invalid]
    reply = asyncio.run(admin.add_team(room, items))
    assert not reply["ok"] and all(r["error"] for r in reply["results"])
    valid = [{"id": "valid", "cmd": "stub"}]
    assert not asyncio.run(admin.add_team(room, valid * 9))["ok"]
    assert not asyncio.run(admin.add_team(room, []))["ok"]
    for cwd in (".", str(path), str(tmp_path / "missing")):
        assert not asyncio.run(admin.add_team(room, valid, cwd))["ok"]
    assert path.read_bytes() == original and not room.agents
    occupied = make_room(tmp_path, agents=[{"id": "present", "cmd": ["stub"]}])
    assert not asyncio.run(admin.add_team(occupied, valid, str(tmp_path)))["ok"]


def test_removed_member_id_becomes_available_in_inherited_channel(tmp_path, monkeypatch):
    room = make_room(tmp_path, agents=[{"id": "review", "cmd": ["stub"]}],
                     channels=[{"id": "team", "agents": []}])
    monkeypatch.setattr(admin, "CONFIG", tmp_path / "config.json")
    monkeypatch.setattr(room, "connect_background", lambda aid: None)

    async def probe(cmd, cwd):
        return {"ok": True}

    monkeypatch.setattr(admin, "probe", probe)

    async def exercise():
        assert await room.remove_agent("review") and admin.remove_agent("review")
        assert admin.existing_ids(room) == []
        assert (await admin.add_team(room, [{"id": "review", "cmd": ["new"]}]))["ok"]
        assert not room.channel.agent_ids and room.specs["review"].cmd == ["new"]
        assert room.specs["review"].cwd == room.snapshot()["cwd"]
        await room.close()

    asyncio.run(exercise())


@pytest.mark.parametrize("reason", ["cancel", "edit", "close", "write"])
def test_interrupted_or_stale_batch_does_not_commit(tmp_path, monkeypatch, reason):
    room = make_room(tmp_path)
    path = tmp_path / "config.json"
    original = path.read_bytes()

    async def probe(cmd, cwd):
        if reason == "cancel":
            raise asyncio.CancelledError
        if reason == "edit":
            path.write_bytes(original + b" ")
        if reason == "close":
            await room.close()
        return {"ok": True}

    def fail_write(cfg, path):
        raise OSError("secret")

    monkeypatch.setattr(admin, "probe", probe)
    if reason == "write":
        monkeypatch.setattr(admin, "write_config", fail_write)
    pending = admin.add_team(room, [{"id": "test", "cmd": "stub"}])
    if reason == "cancel":
        with pytest.raises(asyncio.CancelledError):
            asyncio.run(pending)
    else:
        reply = asyncio.run(pending)
        assert not reply["ok"] and "secret" not in str(reply)
    assert not room.agents and path.read_bytes() == original + (b" " if reason == "edit" else b"")
