"""Offline team regression. Run python scripts/smoke-team.py with requirements installed.

Two clean app processes share one temporary room. HTTP stays inside ASGI, while
the two identical ACP commands use real stdio subprocesses and a shared folder.
"""
from __future__ import annotations

import asyncio
from importlib.util import find_spec
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
import time

SCRIPT = Path(__file__).resolve()
ROOT = SCRIPT.parents[1]
WORK = ROOT.parent / "共享 作业目录"
PYTHON = [sys.executable, "-B", "-X", "utf8"]
NAMES = {"author": "编写", "reviewer": "复核"}
TASKS = {
    "relay": {
        "author": "计算 5、7、11 的合计，生成一张随机回执并写入初稿。",
        "reviewer": "根据上一步交接的合计计算两倍，将原回执和结果写入复核单。",
    },
    "parallel": {
        "author": "计算 1 到 3 的和，写入汇总表。",
        "reviewer": "独立计算 1 到 3 的平方和，写入校验表。",
    },
}
TITLES = {"relay": "交接并复核账单", "parallel": "各自计算一张报表"}


def artifact(mode: str, agent: str) -> Path:
    return WORK / f"{mode}-{agent}.txt"


def execute(prompt: str, sid: str) -> str:
    # The two processes have the same command. Only their prompts identify them.
    assert Path.cwd() == WORK, f"wrong process cwd: {Path.cwd()}"
    identity = re.search(r"房间里的 id 是 `(\w+)`", prompt)
    assert identity, prompt
    agent = identity[1]
    mode, = [key for key, title in TITLES.items() if title in prompt]
    assert TASKS[mode][agent] in prompt and str(WORK) in prompt, prompt
    assert not any(task in prompt for aid, task in TASKS[mode].items() if aid != agent), prompt
    if mode == "relay":
        if agent == "author":
            answer = f"合计 {sum((5, 7, 11))}，回执 {secrets.token_hex(8)}"
        else:
            # No filesystem fallback: only a correctly relayed output can supply the receipt.
            handoff = re.search(r"合计 (\d+)，回执 ([0-9a-f]{16})", prompt)
            assert handoff, "missing relay output"
            answer = f"两倍 {int(handoff[1]) * 2}，已复核回执 {handoff[2]}"
    else:
        values = range(1, 4)
        answer = (f"汇总 {sum(values)}" if agent == "author" else
                  f"平方和 {sum(n*n for n in values)}")

    with Path(artifact(mode, agent).name).open("x", encoding="utf-8") as out:
        out.write(f"{sid}\n{answer}\n")
    if mode == "parallel":
        # Neither prompt can complete before the peer has actually started work.
        peer = "reviewer" if agent == "author" else "author"
        deadline = time.monotonic() + 8
        while not artifact(mode, peer).is_file():
            if time.monotonic() > deadline:
                raise TimeoutError(f"{peer} did not run concurrently")
            time.sleep(.02)
    return answer


def send(**fields) -> None:
    print(json.dumps({"jsonrpc": "2.0", **fields}), flush=True)


def adapter() -> None:
    sid = f"local-{os.getpid()}"
    for raw in sys.stdin.buffer:
        msg = json.loads(raw)
        method, rid, params = msg["method"], msg.get("id"), msg.get("params", {})
        try:
            if method == "initialize":
                send(id=rid, result={"protocolVersion": 1, "agentCapabilities": {},
                                     "agentInfo": {"name": "local-team-test", "version": "1"}})
            elif method == "session/new":
                assert Path(params["cwd"]).resolve() == Path.cwd(), params["cwd"]
                send(id=rid, result={"sessionId": sid})
            elif method == "session/prompt":
                assert params["sessionId"] == sid
                answer = execute(params["prompt"][0]["text"], sid)
                send(method="session/update", params={"sessionId": sid, "update": {
                    "sessionUpdate": "agent_message_chunk",
                    "content": {"type": "text", "text": answer},
                }})
                send(id=rid, result={"stopReason": "end_turn"})
            elif rid is not None:
                send(id=rid, error={"code": -32601, "message": method})
        except Exception as exc:
            send(id=rid, error={"code": -32000, "message": f"{type(exc).__name__}: {exc}"})


async def check(client, mode: str) -> None:
    async def api(path, body=None):
        response = await (client.get(path) if body is None else client.post(path, json=body))
        assert response.is_success, (path, response.status_code, response.text)
        data = response.json()
        if body is not None:
            assert data["ok"], data
        return data

    async def until(path, ready):
        deadline = time.monotonic() + 15
        while True:
            data = await api(path)
            if ready(data):
                return data
            if time.monotonic() > deadline:
                raise TimeoutError(f"{path}: {data}")
            await asyncio.sleep(.05)

    previous_id = None
    cmd = [*PYTHON, str(SCRIPT), "--agent"]
    agents = [{"id": aid, "name": name, "cmd": cmd} for aid, name in NAMES.items()]
    presets = await api("/api/team/presets")
    assert presets["channel_id"] == "main" and presets["agents"], presets
    for preset in presets["agents"]:
        assert {"id", "name", "cmd", "installed", "via_npx"} <= preset.keys(), preset
    if mode == "relay":
        assert presets["can_set_cwd"] and not presets["existing"], presets
        empty = await api("/api/state")
        assert not empty["agents"] and not empty["turns"], empty
        team = await api("/api/team", {"agents": agents, "cwd": str(WORK), "channel_id": "main"})
        assert Path(team["cwd"]).resolve() == WORK, team
        assert sorted(r["id"] for r in team["results"] if r["ok"]) == sorted(NAMES), team
    else:
        assert set(presets["existing"]) == set(NAMES) and not presets["can_set_cwd"], presets
        assert Path(presets["cwd"]).resolve() == WORK, presets
        restored = (await api("/api/jobs"))["job"]
        previous_id = restored["id"]
        assert restored["mode"] == "relay" and restored["status"] == "completed", restored
        assert len(restored["assignments"]) == 2, restored
        for item in restored["assignments"]:
            text = artifact("relay", item["agent"]).read_text(encoding="utf-8").splitlines()[1]
            assert item["result"] == text, restored

    state = await until("/api/state", lambda s: len(s["agents"]) == 2 and
                        all(a["connection"] == "在线" for a in s["agents"]))
    assert Path(state["cwd"]).resolve() == WORK, state
    assert {a["id"]: a["name"] for a in state["agents"]} == NAMES, state
    sessions = {a["id"]: a["session"] for a in state["agents"]}
    assert len(set(sessions.values())) == 2, sessions

    assignments = [{"agent": aid, "task": task} for aid, task in TASKS[mode].items()]
    started = await api("/api/jobs", {"title": TITLES[mode], "mode": mode,
                                      "assignments": assignments, "channel_id": "main"})
    job_id = started["job"]["id"]
    assert job_id and job_id != previous_id, started
    final = await until("/api/jobs", lambda d: d["job"]["status"] != "running")
    job = final["job"]
    assert job["id"] == job_id and job["status"] == "completed", job
    state = await api("/api/state")
    # State snapshots can omit the result text already present in the transcript.
    assert state["job"]["id"] == job_id and state["job"]["status"] == job["status"], state["job"]
    assert [a["seq"] for a in state["job"]["assignments"]] == [a["seq"] for a in job["assignments"]]
    turns = {t["seq"]: t for t in state["turns"]}
    assert len(job["assignments"]) == 2, job
    answers, seqs = {}, {}
    for item in job["assignments"]:
        aid, seq = item["agent"], item["seq"]
        assert item["status"] == "completed" and item["task"] == TASKS[mode][aid], item
        sid, answer = artifact(mode, aid).read_text(encoding="utf-8").splitlines()
        assert sid == sessions[aid] and answer == item["result"], item
        assert turns[seq]["speaker"] == aid and turns[seq]["text"] == answer, turns[seq]
        answers[aid], seqs[aid] = answer, seq
    if mode == "relay":
        assert seqs["author"] < seqs["reviewer"], seqs
        receipt = re.fullmatch(r"合计 23，回执 ([0-9a-f]{16})", answers["author"])
        assert receipt and answers["reviewer"] == f"两倍 46，已复核回执 {receipt[1]}", answers
    else:
        assert answers == {"author": "汇总 6", "reviewer": "平方和 14"}, answers
    report = await client.get("/api/jobs/report.md", params={"job_id": job_id, "channel_id": "main"})
    assert report.is_success and TITLES[mode] in report.text, report.text
    assert all(value in report.text for value in (*answers.values(), *TASKS[mode].values())), report.text
    if previous_id:
        stale = await client.get("/api/jobs/report.md", params={"job_id": previous_id})
        assert stale.status_code == 409, stale.text
    print(f"OK {mode}: {job_id}, {sessions}, {seqs}", flush=True)


async def stage(mode: str) -> None:
    # The portable runtime's python314._pth may point at the original install.
    # Check module resolution before server imports Room and reads any config.
    sys.path.insert(0, str(ROOT))
    for name in ("quickstart", "server", "room", "core"):
        spec = find_spec(name)
        if not spec or not spec.origin or not Path(spec.origin).resolve().is_relative_to(ROOT):
            raise RuntimeError(f"{name} does not resolve to the isolated app")
    import httpx
    import quickstart

    created = quickstart.prepare_real(ROOT)
    assert created == (mode == "relay"), "prepare_real must preserve an existing team"
    # Guard against a bootstrap regression enabling real example commands.
    config = json.loads((ROOT / "config.json").read_text(encoding="utf-8"))
    expected = {} if mode == "relay" else {aid: [*PYTHON, str(SCRIPT), "--agent"] for aid in NAMES}
    if len(config["agents"]) != len(expected) or {a["id"]: a["cmd"] for a in config["agents"]} != expected:
        raise RuntimeError("Unexpected client configuration in temporary room")
    from server import app

    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), trust_env=False,
                                     base_url="http://127.0.0.1") as client:
            await asyncio.wait_for(check(client, mode), 40)


def main() -> None:
    with tempfile.TemporaryDirectory(prefix="acp team smoke ") as folder:
        base = Path(folder).resolve()
        root, home = base / "app", base / "home"
        home.mkdir()
        (base / WORK.name).mkdir()
        # Never copy config.json, data, user skills, local workspaces or a virtualenv.
        for pattern in ("quickstart.py", "server.py", "room.py", "config.example.json",
                        "core/*.py", "web/*.js", "web/*.css", "web/*.svg", "web/index.html", "scripts/smoke-team.py"):
            for source in ROOT.glob(pattern):
                target = root / source.relative_to(ROOT)
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(source, target)
        env = {k: os.environ[k] for k in ("SYSTEMROOT", "WINDIR", "PATHEXT", "LANG") if k in os.environ}
        env.update({k: str(home) for k in ("HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA",
                                           "TEMP", "TMP", "TMPDIR", "XDG_CONFIG_HOME")})
        env["PATH"] = str(Path(sys.executable).parent)
        env["ACP_TEAM_SMOKE_ROOT"] = str(root)
        for mode in ("relay", "parallel"):
            subprocess.run([*PYTHON, str(root / "scripts" / SCRIPT.name), mode],
                           cwd=root, env=env, check=True, timeout=60)
    print("OK: empty room, identical ACP commands, workspace, relay, restart, parallel jobs and reports")


if __name__ == "__main__":
    if len(sys.argv) == 1:
        main()
    elif os.getenv("ACP_TEAM_SMOKE_ROOT") != str(ROOT):
        raise SystemExit("Run python scripts/smoke-team.py without arguments.")
    elif sys.argv[1:] == ["--agent"]:
        adapter()
    elif sys.argv[1] in TASKS:
        asyncio.run(stage(sys.argv[1]))
