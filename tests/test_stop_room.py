"""用临时房间、内存里的 ACP 和 WebSocket 验证停止和切换，不启动外部程序。"""
import asyncio
import importlib.util
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from core.policy import Policy
from tests.test_live_room import Socket


@pytest.fixture
def server(tmp_path, monkeypatch):
    async def no_process(*args, **kwargs):
        pytest.fail("离线测试不应启动外部进程")

    monkeypatch.setattr(asyncio, "create_subprocess_exec", no_process)
    cfg = {"agents": [{"id": "pi", "cmd": ["stub"]}], "conversation": {"mode": "round"},
           "channels": [{"id": "first"}, {"id": "second"}], "skills": {"enabled": False}}
    (tmp_path / "config.json").write_text(json.dumps(cfg), encoding="utf-8")
    (tmp_path / "web").mkdir()
    # server 导入时即读配置。将整个模块的 ROOT 指向临时目录，包括后续切换的房间。
    source = Path(__file__).resolve().parents[1] / "server.py"
    spec = importlib.util.spec_from_file_location("_test_server", source)
    mod = importlib.util.module_from_spec(spec)
    mod.__file__ = str(tmp_path / "server.py")
    monkeypatch.setattr(sys, "path", sys.path.copy())
    monkeypatch.setattr(sys, "argv", [mod.__file__])
    monkeypatch.setitem(sys.modules, spec.name, mod)
    spec.loader.exec_module(mod)
    yield mod
    asyncio.run(mod.ROOM.close())


def test_stop_releases_approval_and_waits_before_restart(server):
    room = server.ROOM
    room.policy = Policy.from_rules({"default_action": "escalate"})
    agent = room.agents["pi"]
    agent.alive, agent.session_id = True, "S1"
    sock = Socket()
    room.sockets.add(sock)

    async def exercise():
        sent, cancelling, release = asyncio.Event(), asyncio.Event(), asyncio.Event()
        replies = []

        async def write(msg):
            if msg.get("method") == "session/prompt":
                sent.set()
            elif msg.get("method") == "session/cancel":
                cancelling.set()
                await release.wait()
            else:
                replies.append(msg)

        agent._write = write
        room.start_background(["pi"], rounds=2)
        await asyncio.wait_for(sent.wait(), 1)
        await agent._dispatch({"id": 90, "method": "session/request_permission",
                               "params": {"toolCall": {"kind": "edit", "title": "写文件"}}})
        await asyncio.sleep(0)
        await room.push_state()
        assert sock.messages[-1]["permission_ids"] == ["perm1"]
        stopping = asyncio.create_task(server.stop())
        await asyncio.wait_for(cancelling.wait(), 1)
        assert room.busy and room.snapshot()["running"]
        assert (await server.run(server.RunBody())).status_code == 409
        assert not room.resolve_permission("perm1", "allow")
        release.set()
        await asyncio.wait_for(stopping, 1)
        assert replies == [{"jsonrpc": "2.0", "id": 90,
                            "result": {"outcome": {"outcome": "cancelled"}}}]
        assert not room.busy and room.task.done() and not room.perm_waiters
        assert not agent._pending and not agent._callbacks and not agent.busy
        assert sock.messages[-1]["permission_ids"] == []
        assert not sock.messages[-1]["running"] and not sock.messages[-1]["active"]
        assert not room.transcript and "已被停止" in room.audit.query(event="run_end")[0]["rule"]
        assert len(room.audit.query(event="run_stopped")) == 1
        # 尚未切入后台协程就停止也应有效。
        room.start_background(["pi"])
        await server.stop()
        assert not room.busy and room.task.cancelled()

    asyncio.run(exercise())


def test_ws_stops_discussion_even_when_adapter_ignores_cancel(server):
    room = server.ROOM
    agent = room.agents["pi"]
    agent.alive, agent.session_id = True, "S1"
    agent.proc = SimpleNamespace(returncode=0)

    class StopSocket(Socket):
        async def accept(self):
            pass

        async def receive_text(self):
            if not room.busy:
                raise server.WebSocketDisconnect()
            return '{"type":"stop"}'

    async def exercise():
        sent = asyncio.Event()

        async def write(msg):
            if msg["method"] == "session/prompt":
                sent.set()
            await asyncio.Future()  # 写管道本身也不返回

        agent._write = write
        await server.discuss(server.DiscussBody(topic="议题"))
        await asyncio.wait_for(sent.wait(), 1)
        sock = StopSocket()
        await asyncio.wait_for(server.ws(sock), 2)
        assert not room.busy and not room.streaming and not agent._pending
        assert not agent.alive and agent.resume_session_id == "S1"
        assert room.status["pi"] != "发言中"
        assert [t.text for t in room.transcript] == ["议题"]
        assert not sock.messages[-1]["running"]

    asyncio.run(exercise())


@pytest.mark.parametrize("idle", [0, 60])
def test_cancel_ack_preserves_session_and_discards_tail(server, idle):
    room = server.ROOM
    agent = room.agents["pi"]
    agent.cfg.idle_timeout = idle
    agent.alive, agent.session_id = True, "S1"
    agent.proc = SimpleNamespace(returncode=0)

    async def exercise():
        sent = asyncio.Event()
        prompts = []

        async def write(msg):
            if msg["method"] == "session/prompt":
                prompts.append(msg["id"])
                if len(prompts) == 1:
                    sent.set()
                    return
            text = "旧尾包" if msg["method"] == "session/cancel" else "本轮回答"
            await agent._dispatch({"method": "session/update", "params": {"update": {
                "sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": text}}}})
            await agent._dispatch({"id": prompts[-1], "result": {"stopReason": "end_turn"}})

        agent._write = write
        room.start_background(["pi"])
        await asyncio.wait_for(sent.wait(), 1)
        await asyncio.wait_for(room.stop(), 1)
        assert not room.transcript and not room.streaming
        assert agent.alive and agent.session_id == "S1"
        room.start_background(["pi"])
        await asyncio.wait_for(room.task, 1)
        assert [turn.text for turn in room.transcript] == ["本轮回答"]

    asyncio.run(exercise())


def test_switch_drains_connections_and_rejects_old_messages(server, monkeypatch):
    first = server.ROOM
    first.perm_seq = 5

    async def exercise():
        started, drained, closing, release = (asyncio.Event() for _ in range(4))

        async def connect(room):
            if room is first:
                started.set()
                try:
                    await asyncio.Future()
                finally:
                    drained.set()

        async def close_agent():
            closing.set()
            await release.wait()

        monkeypatch.setattr(server.Room, "connect_all", connect)
        first.agents["pi"].stop = close_agent
        await server.reconnect()
        await asyncio.wait_for(started.wait(), 1)
        switch = server.ChannelBody(id="second")
        changing = asyncio.create_task(server.switch_channel(switch))
        await asyncio.wait_for(closing.wait(), 1)
        assert drained.is_set() and not first._connections
        assert (await server.switch_channel(switch)).status_code == 409
        assert (await server.say(server.SayBody(text="切换中"))).status_code == 409
        assert (await server.reconnect()).status_code == 409
        release.set()
        assert (await changing).status_code == 200
        assert server.ROOM.channel.id == "second" and server.ROOM.perm_seq == 5
        assert not (await server.submit_message(first, server.SayBody(text="已切换")))["ok"]
        assert not first.transcript and not server.ROOM.transcript

    asyncio.run(exercise())


def test_cannot_switch_mid_message(server):
    room = server.ROOM

    async def exercise():
        posting, release = asyncio.Event(), asyncio.Event()

        async def broadcast(msg):
            posting.set()
            await release.wait()

        room.broadcast = broadcast
        sending = asyncio.create_task(server.say(server.SayBody(text="留在这里", auto=False)))
        await asyncio.wait_for(posting.wait(), 1)
        assert (await server.switch_channel(server.ChannelBody(id="second"))).status_code == 409
        release.set()
        assert (await sending).status_code == 200
        assert server.ROOM is room and [t.text for t in room.transcript] == ["留在这里"]

    asyncio.run(exercise())


def test_socket_accepting_during_switch_does_not_join_next_room(server, monkeypatch):
    class SwitchingSocket(Socket):
        async def accept(self):
            await server.switch_channel(server.ChannelBody(id="second"))

        async def close(self, code):
            self.close_code = code

    async def exercise():
        monkeypatch.setattr(server.Room, "connect_background", lambda self: None)
        sock = SwitchingSocket()
        await server.ws(sock)
        assert sock.close_code == 1012 and not sock.messages
        assert not server.ROOM.sockets

    asyncio.run(exercise())


def test_empty_room_starts_without_spawning_and_prompts_to_add_agent(server):
    (server.ROOT / "config.json").write_text('{"agents": []}', encoding="utf-8")
    server.ROOM = server.Room(server.ROOT)

    async def exercise():
        async with server.lifespan(server.app):
            assert not server.ROOM.web_snapshot()["agents"]
            reply = await server.submit_message(server.ROOM, server.SayBody(text="你好"))
            assert reply["ok"] and "添加 agent" in reply["notice"]
            assert not server.ROOM.busy and server.ROOM.task is None
        assert not server.ROOM._connections

    asyncio.run(exercise())


def test_stale_http_commands_cannot_mutate_current_room(server):
    room = server.ROOM

    async def exercise():
        await room.say_human("不能清掉")
        approval = asyncio.get_running_loop().create_future()
        room.perm_waiters["perm1"] = (approval, {"id": "perm1"})
        stale = {"channel_id": "second"}
        responses = [
            await server.say(server.SayBody(text="旧消息", **stale)),
            await server.discuss(server.DiscussBody(topic="旧议题", **stale)),
            await server.run(server.RunBody(**stale)),
            await server.permission(server.PermBody(id="perm1", optionId="allow", **stale)),
            await server.clear(**stale),
        ]
        for response in responses:
            assert response.status_code == 409
            assert json.loads(response.body) == {"ok": False, "error": "房间已切换，请确认当前房间后重试"}
        assert not room.busy and not approval.done()
        assert [t.text for t in room.transcript] == ["不能清掉"]
        assert room.resolve_permission("perm1", "__cancel__")
        room.perm_waiters.clear()
        assert (await server.clear(channel_id="first")).status_code == 200
        assert not room.transcript

    asyncio.run(exercise())
