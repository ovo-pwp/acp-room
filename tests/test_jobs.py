"""作业从 API 到转录的离线回归。只替换模型响应，不连接真实客户端。"""
import asyncio
import json
from functools import partial
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest

from core import jobs
from core.agent import AcpError
from core.policy import Policy
from tests.test_live_room import Socket
from tests.test_stop_room import server  # 复用隔离导入的 FastAPI 服务，禁用外部进程


@pytest.fixture(autouse=True)
def isolated_policy(tmp_path, monkeypatch):
    monkeypatch.setattr(Policy, "ROOM_CONFIG", tmp_path / "config.json")
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    monkeypatch.setenv("HOME", str(tmp_path))


@pytest.fixture
def api(server):
    path = server.ROOT / "config.json"
    cfg = json.loads(path.read_text(encoding="utf-8"))
    cfg["agents"].append({"id": "qa", "cmd": ["stub"]})
    path.write_text(json.dumps(cfg), encoding="utf-8")
    server.ROOM.store.close()
    server.ROOM = room = server.Room(server.ROOT)
    for aid in room.agents:
        room.status[aid] = "在线"
        room.agents[aid].prompt = AsyncMock(side_effect=AssertionError("意外派发"))
    return server


def payload(**changes):
    return {"title": "交付清单", "mode": "relay", "channel_id": "first",
            "assignments": [{"agent": "pi", "task": "生成"}, {"agent": "qa", "task": "核对"}],
            **changes}


def answer(room, aid, text, reason="end_turn"):
    async def prompt(*args, **kwargs):
        if isinstance(text, Exception):
            raise text
        room.streaming[aid] = text
        return {"stopReason": reason}

    room.agents[aid].prompt = AsyncMock(side_effect=prompt)


async def submit(api, **changes):
    return await api.start_job(api.JobBody(**payload(**changes)))


def test_reject_before_recording_or_dispatching(api):
    room = api.ROOM

    async def exercise():
        first = payload()["assignments"][0]
        for changes in (dict(title=" "), dict(mode="bad"), dict(assignments=[]),
                        dict(assignments=[first, first]), dict(assignments=[dict(first, task=" ")]),
                        dict(assignments=[dict(first, agent="missing")])):
            assert (await submit(api, **changes)).status_code == 400, changes
        assert (await submit(api, channel_id="other")).status_code == 409
        async with api._team_lock:
            assert (await submit(api)).status_code == 409
        room.run_counts.max_requests = 1
        assert "上限" in json.loads((await submit(api)).body)["error"]
        room.run_counts.max_requests = 0
        room.status["qa"] = "未连接"
        assert "qa" in json.loads((await submit(api)).body)["error"]
        room.status["qa"] = "在线"
        room.specs["qa"].cwd = str(api.ROOT / "other-project")
        assert "目录" in json.loads((await submit(api)).body)["error"]
        assert not room.busy and not room.transcript and room.job is None
        assert not (room.store.dir / "job.json").exists()

    asyncio.run(exercise())


@pytest.mark.parametrize("reply,reason", [
    ("", "end_turn"), ("[WAIT]", "end_turn"), ("[TASK_FAILED] 缺少输入", "end_turn"),
    (AcpError("连接失败"), ""), (asyncio.TimeoutError(), ""), ("只处理了一半", "cancelled"),
    ("尚未核对", "max_tokens"), ("尚未核对", "max_turn_requests"), ("暂时无法执行", "refusal"),
])
def test_failed_relay_never_dispatches_next_member(api, reply, reason):
    room = api.ROOM
    answer(room, "pi", reply, reason)

    async def exercise():
        assert (await submit(api)).status_code == 200
        await asyncio.wait_for(room.task, 2)
        first, second = room.job["assignments"]
        assert first["status"] == "failed" and first["error"]
        assert second["status"] == "cancelled" and room.job["status"] == "failed"
        room.agents["qa"].prompt.assert_not_awaited()
        assert not room.busy and not room.streaming and room.run_counts.requests == 1

    asyncio.run(exercise())


def test_tool_budget_blocks_next_assignment_even_if_adapter_keeps_replying(api):
    room = api.ROOM
    room.run_counts.max_executions = 1

    async def prompt(*args, **kwargs):
        await room._on_update({"agent": "pi", "params": {"update": {
            "sessionUpdate": "tool_call", "toolCallId": "read-1", "kind": "read"}}})
        room.streaming["pi"] = "已读取第一份清单"
        return {"stopReason": "end_turn"}

    async def exercise():
        room.agents["pi"].prompt = prompt
        assert (await submit(api)).status_code == 200
        await asyncio.wait_for(room.task, 2)
        first, second = room.job["assignments"]
        assert first["tools"] == 1 and second["status"] in {"failed", "cancelled"}
        room.agents["qa"].prompt.assert_not_awaited()

    asyncio.run(exercise())


def test_parallel_partial_results_report_and_clear(api):
    room = api.ROOM
    answer(room, "pi", "")
    answer(room, "qa", "核对完成，共三项。")

    async def exercise():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=api.app), trust_env=False,
                                     base_url="http://test") as client:
            result = await client.post("/api/jobs", json=payload(mode="parallel"))
            job_id = result.json()["job"]["id"]
            await asyncio.wait_for(room.task, 2)
            await room.say_human("与本次作业无关")
            job = (await client.get("/api/jobs")).json()["job"]
            first, second = job["assignments"]
            assert job["status"] == "partial" and first["status"] == "failed"
            assert second["status"] == "completed" and second["result"] == "核对完成，共三项。"
            assert first["result"] == "" and first["seq"] is None
            assert (await client.get("/api/jobs?channel_id=other")).status_code == 409
            url = "/api/jobs/report.md?job_id="
            assert (await client.get(url + "stale")).status_code == 409
            report = await client.get(url + job_id)
            assert report.headers["content-type"].startswith("text/markdown")
            assert first["error"] in report.text and second["result"] in report.text
            assert "与本次作业无关" not in report.text
            assert (await client.post("/api/clear")).status_code == 200
            assert (await client.get("/api/jobs")).json()["job"] is None
            assert (await client.get(url + job_id)).status_code == 409
            assert not (room.store.dir / "job.json").exists()

    asyncio.run(exercise())


def test_immediate_stop_and_double_submit_cannot_overwrite_job(api, monkeypatch):
    room = api.ROOM

    async def exercise():
        assert (await submit(api)).status_code == 200
        original = room.job
        assert (await submit(api, title="抢占")).status_code == 409
        assert (await api.run(api.RunBody())).status_code == 409
        assert (await api.clear()).status_code == 409
        await api.stop()
        assert room.job is original and original["status"] == "cancelled"
        assert not room.transcript and not room.busy
        assert jobs.load_latest(room.store.dir)["status"] == "cancelled"

        def failed_save(_):
            raise OSError("写入失败")

        monkeypatch.setattr(jobs, "save", failed_save)
        assert (await submit(api)).status_code == 500
        assert room.job is original and not room.busy

    asyncio.run(exercise())


@pytest.mark.parametrize("mode,stop", [("relay", "user"), ("parallel", "user"), ("relay", "budget")])
def test_interrupted_job_keeps_existing_result_without_replaying(api, mode, stop):
    room = api.ROOM
    path = room.store.dir / "job.json"
    answer(room, "pi", "产物已生成")

    async def exercise():
        started, stopped = asyncio.Event(), asyncio.Event()

        async def hang(*args, **kwargs):
            started.set()
            try:
                await asyncio.Future()
            finally:
                stopped.set()

        room.agents["qa"].prompt = hang
        if stop == "budget":
            room.run_budget = 0.5
        assert (await submit(api, mode=mode)).status_code == 200
        await asyncio.wait_for(started.wait(), 2)
        interrupted = path.read_bytes()
        if stop == "user":
            await asyncio.wait_for(api.stop(), 2)
        else:
            await asyncio.wait_for(room.task, 2)
            assert "上限" in room.job["reason"]
        assert stopped.is_set() and not room.busy and room.job["status"] == "partial"
        assert room.job["assignments"][1]["status"] == "cancelled"
        await room.close()
        path.write_bytes(interrupted)  # 模拟服务在第二位成员回复前退出
        api.ROOM = restored = api.Room(api.ROOT)
        job = json.loads((await api.latest_job()).body)["job"]
        first, second = job["assignments"]
        assert job["status"] == "partial" and first["result"] == "产物已生成"
        assert second["status"] == "cancelled" and not restored.busy and restored.task is None
        assert [t.speaker for t in restored.transcript] == ["human", "pi"]

    asyncio.run(exercise())


def test_malformed_saved_job_cannot_break_report(api):
    room = api.ROOM
    path = room.store.dir / "job.json"
    valid = jobs.plan(room, "测试", "relay", payload()["assignments"])
    for broken in ({"status": "running", "assignments": [{"agent": "pi", "status": "queued"}]},
                   dict(valid, status="unknown"), dict(valid, assignments=[]),
                   dict(valid, assignments=[dict(valid["assignments"][0], status="unknown")])):
        path.write_text(json.dumps(broken), encoding="utf-8")
        assert jobs.load_latest(room.store.dir) is None


@pytest.mark.parametrize("mode", ["relay", "parallel", "stop"])
def test_save_error_after_submission_still_pushes_final_state(api, monkeypatch, mode):
    room = api.ROOM
    socket = Socket()
    room.sockets.add(socket)
    answer(room, "pi", "已生成清单")
    answer(room, "qa", "清单已核对")

    def fail(_):
        raise OSError("目录不可写")

    async def exercise():
        assert (await submit(api, mode="parallel" if mode == "parallel" else "relay")).status_code == 200
        monkeypatch.setattr(jobs, "save", fail)
        if mode == "stop":
            await api.stop()
        else:
            await asyncio.wait_for(room.task, 2)
            assert "已生成清单" in jobs.report(jobs.details(room))
        if mode == "relay":
            room.agents["qa"].prompt.assert_not_awaited()
        state = socket.messages[-1]
        assert not room.busy and not state["running"] and state["job"]["status"] != "running"
        assert "导出" in state["job"]["reason"]

    asyncio.run(exercise())


def test_deadline_cancels_approval_before_disconnect(api):
    room = api.ROOM
    room.policy = Policy.from_rules({"default_action": "escalate"})
    room.run_budget = 0.5
    agent = room.agents["pi"]
    del agent.prompt  # 使用真实 ACP 请求逻辑，仅替换 stdio
    agent.alive, agent.session_id, agent.proc = True, "S", SimpleNamespace(returncode=0)
    replies = []

    async def write(msg):
        if msg.get("method") == "session/prompt":
            await agent._dispatch({"id": 11, "method": "session/request_permission", "params": {}})
        elif msg.get("method") == "session/cancel":
            await agent._dispatch({"id": 1, "result": {"stopReason": "cancelled"}})
        else:
            replies.append(msg["result"])

    async def exercise():
        agent._write = write
        room.agents["qa"].cancel = AsyncMock()
        await submit(api)
        await asyncio.wait_for(room.task, 2)
        assert not room.busy and room.job["status"] == "cancelled"
        room.agents["qa"].cancel.assert_not_awaited()
        assert agent.alive and not agent._pending and not room.perm_waiters
        assert replies == [{"outcome": {"outcome": "cancelled"}}]

    asyncio.run(exercise())


def test_ending_one_assignment_only_withdraws_its_own_permission(api):
    room = api.ROOM
    room.policy = Policy.from_rules({"default_action": "escalate"})

    async def exercise():
        ready, cards, requests = asyncio.Event(), {}, {}

        async def capture(msg):
            if msg["type"] == "permission":
                cards[msg["agent"]] = msg["id"]
                if len(cards) == 2:
                    ready.set()

        async def prompt(aid, *args, **kwargs):
            params = {"toolCall": {"toolCallId": "same"}, "options": [{"optionId": "yes"}]}
            requests[aid] = asyncio.create_task(room._on_permission({"agent": aid, "params": params}))
            if aid == "pi":
                await ready.wait()
                raise asyncio.TimeoutError
            await requests[aid]
            room.streaming[aid] = "核对完成"
            return {"stopReason": "end_turn"}

        room.broadcast = capture
        for aid, client in room.agents.items():
            client.prompt = partial(prompt, aid)
        await submit(api, mode="parallel")
        await asyncio.wait_for(ready.wait(), 1)
        assert (await asyncio.wait_for(requests["pi"], 1))["outcome"]["outcome"] == "cancelled"
        assert not room.resolve_permission(cards["pi"], "yes")
        assert room.resolve_permission(cards["qa"], "yes")
        await asyncio.wait_for(room.task, 1)
        assert requests["qa"].result()["outcome"]["optionId"] == "yes"
        assert room.job["status"] == "partial" and not room.perm_waiters

    asyncio.run(exercise())
