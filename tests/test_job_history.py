"""Offline checks for the history window, opt-in isolation, and revision validation."""
import asyncio
import json

from core import jobs
from tests.test_jobs import api, answer, isolated_policy, payload, server, submit


def test_history_retention_reports_and_clear(api):
    room = api.ROOM
    answer(room, "pi", "我交付了一张清单。")
    answer(room, "qa", "清单已经核对。")

    async def exercise():
        # Seed the archive without dispatching 40 extra jobs.
        for index in range(jobs.HISTORY_SIZE + 1):
            job = jobs.plan(room, f"作业{index}", "relay", payload()["assignments"])
            for item in job["assignments"]:
                item["status"] = "completed"
            job["status"] = "completed"
            room.job_history = jobs._archive(room)
            room.job = job
        assert (await submit(api, title="第一次")).status_code == 200
        await room.task
        first = room.job["id"]
        assert (await submit(api, title="第二次")).status_code == 200
        await room.task
        hist = json.loads((await api.job_history("first")).body)["jobs"]
        assert len(hist) == 40
        assert [j["title"] for j in hist[:2]] == ["第二次", "第一次"]
        assert len({j["id"] for j in hist}) == 40
        assert (await api.job_history("second")).status_code == 409
        assert (await api.job_by_id("gone")).status_code == 404
        assert (await api.job_by_id(first, "second")).status_code == 409
        result = await api.historical_report(first, "first")
        assert "第一次" in result.body.decode() and "第二次" not in result.body.decode()
        assert "清单已经核对" in result.body.decode()
        assert (await api.job_report(first, "first")).status_code == 409
        assert (await api.clear("first")).status_code == 200
        assert jobs.history(room) == []
        assert (await api.historical_report(first)).status_code == 404
        assert not (room.store.dir / "job-history.json").exists()

    asyncio.run(exercise())


def test_race_requires_two_agents_and_current_head(api, monkeypatch):
    room = api.ROOM
    mock = {"head": "a" * 40, "available": True, "dirty": False}
    monkeypatch.setattr(api.worktrees, "inspect_repo", lambda cwd: mock)

    async def exercise():
        head = mock["head"]
        assert (await submit(api, mode="race", base="b"*40)).status_code == 409
        assert (await submit(api, mode="race", base=head,
                             assignments=payload()["assignments"][:1])).status_code == 400
        assert (await submit(api, mode="relay", isolated=True, base=head)).status_code == 400
        assert not room.job and not room.transcript and not room.busy
        mock.update(available=False, reason="请安装 Git")
        assert (await submit(api, mode="parallel", isolated=True, base=head)).status_code == 400
        assert not room.busy and not room.transcript

    asyncio.run(exercise())


def test_revision_routing_and_expired_workspace(api, monkeypatch):
    room = api.ROOM
    j = jobs.plan(room, "派发", "race", payload()["assignments"], base="a"*40)
    assert j["isolated"]
    assert j["assignments"][0]["task"] == j["assignments"][1]["task"]
    j["status"] = "completed"
    j["assignments"][0]["workspace"] = {"path": "absent", "branch": "missing", "base": "a"*40}
    room.job = j
    monkeypatch.setattr(api.worktrees, "validate", lambda *_: False)

    async def exercise():
        async def check(aid="pi", text="意见", channel="first"):
            return (await api.revise_job(j["id"], api.RevisionBody(
                agent=aid, feedback=text, channel_id=channel))).status_code
        assert await check(channel="second") == 409
        assert await check(aid="qa") == 404
        assert await check(text=" ") == 400
        assert await check(text="字"*2001) == 400
        assert await check() == 409
        assert not room.busy and room.job is j
        assert (await api.workspace_changes(j["id"], "qa", "diff")).status_code == 404
        assert (await api.workspace_changes(j["id"], "pi", "patch", "second")).status_code == 409

    asyncio.run(exercise())
