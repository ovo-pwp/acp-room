"""Offline end-to-end check: python scripts/smoke-worktrees.py (Git + app dependencies)."""
from __future__ import annotations

import asyncio
from importlib.util import find_spec
import json
import os
from pathlib import Path
import secrets
import shutil
import subprocess
import sys
import tempfile
import time

SCRIPT = Path(__file__).resolve()
ROOT = SCRIPT.parents[1]
HOME = ROOT.parent / "home"
PROJECT = ROOT.parent / "测试 项目"
PYTHON = [sys.executable, "-B", "-X", "utf8"]
MEMBERS = ("alpha", "beta")
TARGET = "同名 文件.txt"
FEEDBACK = "按意见改为第二版 BRAVO-739"


def git(*args, data=b""):
    return subprocess.run(["git", *args], cwd=PROJECT, input=data, check=True,
                          capture_output=True, timeout=20).stdout


def setup():
    PROJECT.mkdir()
    git("init", "-q")
    git("config", "user.name", "Offline test")
    git("config", "user.email", "test@example.invalid")
    git("config", "core.autocrlf", "false")
    (PROJECT / TARGET).write_bytes(b"baseline\n")
    git("add", TARGET)
    git("commit", "-qm", "initial")
    (PROJECT / TARGET).write_bytes(b"user edit\n")
    (PROJECT / "draft").write_bytes(b"untracked\n")
    config = {"agents": [{"id": aid, "cmd": [*PYTHON, str(SCRIPT), "--agent", aid],
                          "permission": "deny"} for aid in MEMBERS],
              "cwd": str(PROJECT), "skills": {"enabled": False}, "bench": {"enabled": False},
              "conversation": {"mode": "round", "run_budget_seconds": 45}}
    (ROOT / "config.json").write_text(json.dumps(config), encoding="utf-8")


def execute(aid, sid, text):
    here = Path.cwd().resolve()
    assert here.is_relative_to(HOME / ".acp-room" / "worktrees"), here
    assert str(here) in text and f"房间里的 id 是 `{aid}`" in text
    assert not (here / "draft").exists()
    revision = FEEDBACK in text
    version = 2 if revision else 1
    # A receipt for each real prompt makes duplicate execution or feedback to the wrong
    # member visible even if that process fails before it can return its result.
    with (HOME / f"{aid}-{version}.receipt").open("x", encoding="utf-8") as out:
        json.dump([sid, str(here)], out)
    if revision:
        assert aid == "alpha" and (here / TARGET).read_bytes() == b"alpha-v1\n"
    else:
        assert (here / TARGET).read_bytes() == b"baseline\n"
        peer = "beta" if aid == "alpha" else "alpha"
        deadline = time.monotonic() + 12
        while not (HOME / f"{peer}-1.receipt").exists():
            if time.monotonic() > deadline:
                raise TimeoutError("race members did not overlap")
            time.sleep(.02)
    value = f"{aid}-v{version}"
    (here / TARGET).write_bytes((value + "\n").encode())
    return f"写入完成 {value}"


def adapter(aid):
    def send(**kwargs):
        print(json.dumps({"jsonrpc": "2.0", **kwargs}), flush=True)

    sid = secrets.token_hex(10)
    for line in sys.stdin.buffer:
        message = json.loads(line)
        method, rid, params = message["method"], message.get("id"), message["params"]
        try:
            if method == "initialize":
                send(id=rid, result={"protocolVersion": 1, "agentCapabilities": {}})
            elif method == "session/new":
                assert Path(params["cwd"]).resolve() == Path.cwd().resolve()
                send(id=rid, result={"sessionId": sid})
            elif method == "session/prompt":
                assert params["sessionId"] == sid
                text = execute(aid, sid, params["prompt"][0]["text"])
                send(method="session/update", params={"sessionId": sid, "update": {
                    "sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": text}}})
                send(id=rid, result={"stopReason": "end_turn"})
            elif rid is not None:
                send(id=rid, error={"code": -32601, "message": method})
        except Exception as exc:
            send(id=rid, error={"code": -32000, "message": f"{type(exc).__name__}: {exc}"})


async def check(client, restored):
    async def api(path, body=None):
        res = await (client.get(path) if body is None else client.post(path, json=body))
        assert res.is_success, (path, res.status_code, res.text)
        return res.json()

    async def wait(path, ready):
        deadline = time.monotonic() + 40
        while not ready(data := await api(path)):
            if time.monotonic() >= deadline:
                raise TimeoutError(f"{path}: {data}")
            await asyncio.sleep(.05)
        return data

    async def finished(started):
        job = (await wait("/api/jobs", lambda d: d["job"]["status"] != "running"))["job"]
        assert job["id"] == started["job"]["id"] and job["status"] == "completed", job
        return job

    def sessions(state):
        return {a["id"]: a["session"] for a in state["agents"]}

    async def review(job, item, version):
        aid, ws = item["agent"], item["workspace"]
        sid, directory = json.loads((HOME / f"{aid}-{version}.receipt").read_text(encoding="utf-8"))
        assert directory == ws["path"] and sid not in original.values()
        state = await api("/api/state")
        turn, = [t for t in state["turns"] if t["seq"] == item["seq"]]
        assert sessions(state) == original and turn["session"] == sid, turn
        value = f"{aid}-v{version}"
        assert item["result"] == "写入完成 " + value
        assert (Path(directory) / TARGET).read_bytes() == (value + "\n").encode()
        url = f"/api/jobs/{job['id']}/workspaces/{aid}/"
        changes = await api(url + "diff")
        change, = changes["files"]
        assert not changes["truncated"] and change["path"] == TARGET and change["status"] == "M"
        assert "-baseline" in change["diff"] and "+" + value in change["diff"]
        patch = await client.get(url + "patch")
        assert patch.is_success and patch.content == change["diff"].encode()
        git("apply", "--check", "--cached", "-", data=patch.content)

    if not restored:
        index = (PROJECT / ".git" / "index").read_bytes()
        state = await wait("/api/state", lambda s: len(s["agents"]) == 2 and
                           all(a["connection"] == "在线" for a in s["agents"]))
        original = sessions(state)
        assert len(set(original.values())) == 2 and all(original.values())
        info = await api("/api/workspace")
        assert info["available"] and info["dirty"], info
        race = await finished(await api("/api/jobs", {
            "title": "独立更新同名文件", "mode": "race", "base": info["head"],
            "channel_id": "main", "cwd": str(PROJECT),
            "assignments": [{"agent": aid, "task": ""} for aid in MEMBERS]}))
        a, b = race["assignments"]
        for key in ("path", "branch"):
            assert a["workspace"][key] != b["workspace"][key]
        for item in (a, b):
            assert item["workspace"]["base"] == info["head"]
            await review(race, item, 1)
        revised = await finished(await api(f"/api/jobs/{race['id']}/revise", {
            "agent": "alpha", "feedback": FEEDBACK, "channel_id": "main"}))
        edit, = revised["assignments"]
        assert edit["agent"] == "alpha" and edit["workspace"] == a["workspace"]
        await review(revised, edit, 2)
        await review(race, b, 1)
        assert (PROJECT / ".git" / "index").read_bytes() == index

    latest, first = (await api("/api/jobs/history"))["jobs"]
    assert first["mode"] == "race" and latest["revision_of"] == first["id"]
    assert latest["feedback"] == FEEDBACK and first["status"] == latest["status"] == "completed"
    for job, outputs in ((first, ["alpha-v1", "beta-v1"]), (latest, ["alpha-v2"])):
        details = (await api("/api/jobs/" + job["id"]))["job"]
        assert [a["result"] for a in details["assignments"]] == ["写入完成 " + s for s in outputs]
    assert {p.stem for p in HOME.glob("*.receipt")} == {"alpha-1", "beta-1", "alpha-2"}
    assert (PROJECT / TARGET).read_bytes() == b"user edit\n"
    assert (PROJECT / "draft").read_bytes() == b"untracked\n"
    assert git("show", "HEAD:" + TARGET) == b"baseline\n"


async def stage(restored):
    sys.path.insert(0, str(ROOT))  # 包括使用 python314._pth 的便携版
    for name in ("server", "room", "core"):
        spec = find_spec(name)
        if not spec or not spec.origin or not Path(spec.origin).resolve().is_relative_to(ROOT):
            raise RuntimeError("Not running the temporary app")
    if not restored:
        setup()
    import httpx
    from server import app
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), trust_env=False,
                                     base_url="http://127.0.0.1") as client:
            await check(client, restored)


def main():
    git_exe = shutil.which("git")
    if not git_exe:
        raise SystemExit("This smoke check requires Git.")
    with tempfile.TemporaryDirectory(prefix="acp wt ") as tmp:
        root = Path(tmp).resolve() / "app"
        home = root.parent / "home"
        home.mkdir()
        (root / "web").mkdir(parents=True)
        for pattern in ("room.py", "server.py", "core/*.py", "scripts/" + SCRIPT.name):
            for src in ROOT.glob(pattern):
                target = root / src.relative_to(ROOT)
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(src, target)
        env = {k: os.environ[k] for k in ("SYSTEMROOT", "WINDIR", "PATHEXT", "LANG") if k in os.environ}
        env.update({k: str(home) for k in ("HOME", "USERPROFILE", "TEMP", "TMP", "TMPDIR",
                                           "XDG_CONFIG_HOME", "APPDATA", "LOCALAPPDATA")})
        env.update(ACP_WT_ROOT=str(root), GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull,
                   GIT_ALLOW_PROTOCOL="", GIT_OPTIONAL_LOCKS="0",
                   PATH=os.pathsep.join([str(Path(sys.executable).parent), str(Path(git_exe).parent)]))
        for mode in ("race", "restore"):
            subprocess.run([*PYTHON, str(root / "scripts" / SCRIPT.name), mode],
                           cwd=root, env=env, check=True, timeout=90)
    print("OK: isolated race, diff, applicable patches, targeted revision, chat sessions and restart")


if __name__ == "__main__":
    if len(sys.argv) == 1:
        main()
    elif os.getenv("ACP_WT_ROOT") != str(ROOT) or Path.home().resolve() != HOME:
        raise SystemExit("Run python scripts/smoke-worktrees.py without arguments.")
    elif sys.argv[1] == "--agent":
        adapter(sys.argv[2])
    elif sys.argv[1] in ("race", "restore"):
        asyncio.run(stage(sys.argv[1] == "restore"))
