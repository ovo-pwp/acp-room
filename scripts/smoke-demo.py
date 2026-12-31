"""Offline integration check. Run with python scripts/smoke-demo.py after installing requirements."""
from __future__ import annotations

import asyncio
import json
import os
import re
import socket
import sys
import tempfile
from pathlib import Path

import httpx
import uvicorn
import websockets

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import demo  # noqa: E402


async def until(ws, test):
    while True:
        event = json.loads(await asyncio.wait_for(ws.recv(), 10))
        if test(event):
            return event


async def check(url):
    socket_url = url.replace("http:", "ws:") + "/ws?updates=1"
    async with httpx.AsyncClient(base_url=url, trust_env=False, timeout=8) as client:
        html = (await client.get("/")).text
        assert "离线演示" in html
        for src in re.findall(r'(?:href|src)="(/static/[^"]+)"', html):
            assert (await client.get(src)).status_code == 200, src
        for _ in range(100):
            state = (await client.get("/api/state?summary=1")).json()
            if len(state["agents"]) == 2 and all(a["connection"] == "在线" for a in state["agents"]):
                break
            await asyncio.sleep(.1)
        else:
            raise RuntimeError("Demo agents did not connect")
        assert "turns" not in state
        assert (await client.post("/api/memory/promote", json={})).status_code == 403
        assert (await client.post("/api/say", json={"text": "bad", "images": [{"id": "missing"}]})).status_code == 400
        async with websockets.connect(socket_url) as ws:
            assert json.loads(await ws.recv())["turns"] == []
            await ws.send(json.dumps({"type": "say", "text": "@plan 试行短会", "speakers": ["plan"]}))
            await until(ws, lambda m: m["type"] == "chunk")
            # Reconnect mid-turn. The peer must receive the prefix or the committed turn.
            async with websockets.connect(socket_url) as other:
                snap = json.loads(await other.recv())
                assert snap["streaming"].get("plan") or len(snap["turns"]) == 2
                if snap["running"]:
                    inserted = (await client.post("/api/say", json={"text": "补充要求"})).json()
                    assert inserted["ok"] and inserted.get("notice")
                    await until(other, lambda m: m["type"] == "state" and not m["running"])
                await other.send(json.dumps({"type": "sync"}))
                full = await until(other, lambda m: m["type"] == "state" and "turns" in m)
                turns = full["turns"]
                assert sum(t["speaker"] == "plan" for t in turns) == 1
                assert not full["streaming"]
                tail = (await client.get("/api/history?limit=1")).json()
                assert tail["turns"] == turns[-1:]
                assert (await client.get("/api/perf?refresh=1")).status_code == 200
                # 停止正在逐字输出的代理，等服务端确认清理，再立即启动讨论。
                await other.send(json.dumps({"type": "say", "text": "@review 测试停止", "speakers": ["review"]}))
                await until(other, lambda m: m["type"] == "chunk" and m["agent"] == "review")
                await other.send(json.dumps({"type": "stop"}))
                stopped = await until(other, lambda m: m["type"] == "state" and not m["running"])
                assert stopped["active"] == [] and stopped["permission_ids"] == []
                await other.send(json.dumps({"type": "ping"}))
                await until(other, lambda m: m["type"] == "pong")
                started = await client.post("/api/discuss", json={"topic": "如何缩短周会？", "max_rounds": 3})
                assert started.json()["ok"]
                other_run = await client.post("/api/discuss", json={"topic": "不应重复启动", "method": "oxford"})
                assert other_run.status_code == 409
                await until(other, lambda m: m["type"] == "state" and m["running"])
                await until(other, lambda m: m["type"] == "state" and not m["running"])
                export = await client.get("/api/export.md")
                assert export.status_code == 200
                assert "共识" in export.text and "下一步" in export.text
                assert "不应重复启动" not in export.text
        # Legacy clients still receive complete state messages.
        async with websockets.connect(url.replace("http:", "ws:") + "/ws") as ws:
            assert json.loads(await ws.recv())["turns"]
            await ws.send(json.dumps({"type": "say", "text": "legacy", "auto": False}))
            snapshot = await until(ws, lambda m: m["type"] == "state")
            assert snapshot["turns"][-1]["text"] == "legacy"
        print("OK: assets, two ACP agents, streaming, reconnect, history, stop, discussion, export and legacy WS")


async def main():
    os.environ["NO_PROXY"] = "127.0.0.1,localhost"
    with tempfile.TemporaryDirectory(prefix="acp-smoke-") as folder, socket.socket() as sock:
        root = Path(folder)
        demo.prepare(root)
        sys.path.insert(0, folder)
        from server import app
        sock.bind(("127.0.0.1", 0))
        config = uvicorn.Config(demo.demo_app(app), log_level="warning")
        server = uvicorn.Server(config)
        task = asyncio.create_task(server.serve(sockets=[sock]))
        try:
            while not server.started:
                if task.done():
                    await task
                    raise RuntimeError("Server did not start")
                await asyncio.sleep(.05)
            await asyncio.wait_for(check(f"http://127.0.0.1:{sock.getsockname()[1]}"), 45)
        finally:
            server.should_exit = True
            await task


if __name__ == "__main__":
    asyncio.run(main())
