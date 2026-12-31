"""独立工作树会话的生命周期与聊天隔离。临时配置、内存进程，不启动客户端。"""
import asyncio
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from core import agent, context, jobs, skills
from core.arbitration import arbitrate
from room import Turn
from tests.test_jobs import api, isolated_policy, server  # noqa: F401  复用房间与禁止启动进程的夹具


@pytest.fixture(autouse=True)
def local_skills(tmp_path, monkeypatch):
    # Skills 从模块常量读配置，与 Room(root) 的目录相互独立。
    monkeypatch.setattr(skills, "ROOM_CONFIG", tmp_path / "config.json")


@pytest.mark.parametrize("cancel_body", [False, True])
def test_cancel_during_shutdown_reaps_worker_before_unregister(api, cancel_body):
    room = api.ROOM
    original = room.agents["pi"]
    original.alive = True

    async def exercise():
        ready, stopping, release = asyncio.Event(), asyncio.Event(), asyncio.Event()

        class Process:
            returncode = None
            stdin = SimpleNamespace(close=Mock())

            async def wait(self):
                stopping.set()
                await release.wait()
                self.returncode = 0
                return self.returncode

        process = Process()

        async def run():
            async with room.workspace_worker("pi", str(api.ROOT / "worktree")) as worker:
                worker.proc = process
                ready.set()
                if cancel_body:
                    await asyncio.Future()

        task = asyncio.create_task(run())
        await asyncio.wait_for(ready.wait(), 1)
        if cancel_body:
            task.cancel()
        # 正常退出和取消退出都可能在等待进程关闭时再收到停止请求。
        await asyncio.wait_for(stopping.wait(), 1)
        task.cancel()
        await asyncio.sleep(0)
        try:
            assert not task.done()
            assert room._active_agent("pi").proc is process
        finally:
            release.set()
            with pytest.raises(asyncio.CancelledError):
                await asyncio.wait_for(task, 1)
        process.stdin.close.assert_called_once_with()
        assert process.returncode == 0
        assert not room._workspace_workers and room._active_agent("pi") is original
        assert original.alive and room.status["pi"] == "在线"

    asyncio.run(exercise())


def test_workspace_environment_strips_git_overrides_only_for_worker(api, monkeypatch):
    room = api.ROOM
    inherited = {"GIT_DIR": "main/.git", "GIT_INDEX_FILE": "main/index",
                 "PWD": "main", "LANG": "C", "TOOL_PROFILE": "default"}
    configured = {"Git_Work_Tree": "main", "GIT_COMMON_DIR": "main/.git",
                  "TOOL_PROFILE": "synthetic", "GITHUB_TEST": "keep"}
    monkeypatch.setattr(agent, "os", SimpleNamespace(environ=inherited))
    room.specs["pi"].env = configured
    original = room.agents["pi"]
    normal = original._environment()
    worktree = str(api.ROOT / "隔离 工作区")

    async def exercise():
        async with room.workspace_worker("pi", worktree) as worker:
            env = worker._environment()
            assert not any(key.upper().startswith("GIT_") for key in env)
            assert env["PWD"] == worker.cfg.cwd == worktree
            assert env["TOOL_PROFILE"] == "synthetic" and env["GITHUB_TEST"] == "keep"
            assert env["LANG"] == "C" and env["PYTHONIOENCODING"] == "utf-8"
        assert original._environment() == normal
        assert normal["GIT_INDEX_FILE"] == "main/index" and normal["Git_Work_Tree"] == "main"
        assert original.cfg.cwd == room.cwd and normal["PWD"] == "main"

    asyncio.run(exercise())


def test_workspace_turns_persist_for_reports_but_not_chat_skills_or_arbitration(api, monkeypatch):
    room = api.ROOM
    topic = "@pi 讨论普通聊天主题"
    title = "仅限隔离工作树的目标"
    task = "隔离目录分工标记"
    reply = "隔离回复标记 [USE_SKILL: private-only]"
    workspace = {"path": str(api.ROOT / "worker"), "branch": "synthetic", "base": "a" * 40}
    monkeypatch.setattr(jobs.worktrees, "create", lambda *args: dict(workspace))

    async def respond(worker, prompt, **kwargs):
        assert worker.workspace and worker.cfg.cwd == workspace["path"]
        assert title in prompt and task in prompt
        worker.session_id = "isolated-qa"
        room.streaming[worker.cfg.id] = reply
        return {"stopReason": "end_turn"}

    monkeypatch.setattr(agent.AcpAgent, "prompt", respond)

    def check(current):
        assert [turn.isolated for turn in current.transcript] == [False, False, True, True]
        first, last = current.transcript[-2:]
        assert first.speaker == "human" and title in first.text and task in first.text
        assert last.speaker == "qa" and last.text == reply and last.session == "isolated-qa"
        assert jobs.details(current)["assignments"][0]["result"] == reply

        current.skills.enabled = True
        current.skills.catalog_prompt = Mock(return_value="")
        prompt = current._prompt_for("pi", "")
        assert topic in prompt
        assert all(marker not in prompt for marker in (title, task, reply, "private-only"))
        current.skills.catalog_prompt.assert_called_once_with(agent_id="pi", query=topic)
        assert current._last_human_text() == topic
        assert current._activity() == {"pi": 1, "qa": 0}
        # 最近两条正常消息不能被隔离作业挤出窗口。
        assert context.activity(current.transcript, ["pi", "qa"], window=2) == current._activity()
        grant = arbitrate(text=current._last_human_text(), explicit=None,
                          roster=current._roster(), activity=current._activity())
        assert grant.speakers == ["pi"]

    async def exercise():
        await room.say_human(topic)
        await room._commit(Turn(seq=0, speaker="pi", name="pi", text="普通回复", ts=1))
        room.skills.wants = Mock(return_value=["private-only"])
        room.skills.queue_injection = Mock()
        plan = jobs.plan(room, title, "parallel", [{"agent": "qa", "task": task}],
                         isolated=True, base=workspace["base"])
        jobs.start(room, plan)
        await asyncio.wait_for(room.task, 2)
        assert room.job["status"] == "completed", room.job
        room.agents["qa"].prompt.assert_not_awaited()
        room.skills.wants.assert_not_called()
        room.skills.queue_injection.assert_not_called()
        check(room)
        await room.close()
        api.ROOM = api.Room(api.ROOT)
        check(api.ROOM)

    asyncio.run(exercise())
