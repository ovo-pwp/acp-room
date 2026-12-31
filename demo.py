"""python demo.py [--port 8771]  启动仅供本机体验的临时房间。

两个模拟角色通过真实 ACP stdio 协议收发模板回复。无需模型、密钥或用户配置。
"""

from __future__ import annotations

import argparse
import asyncio
import json
import re
import shutil
import sys
import tempfile
from pathlib import Path


ROLES = {"plan": ("策划", "#4cbdaf"), "review": ("评审", "#edaa54")}


def reply(role: str, topic: str, note: str) -> str:
    """固定话术模拟两种视角，按主持人指令演示讨论阶段。"""
    plan = role == "plan"
    if "阶段 5/5" in note or "评委总结" in note:
        return (f"**共识**\n围绕「{topic}」做一次小范围试验。\n\n"
                "**分歧**\n是否需要先收集一周的对照数据。\n\n"
                "**下一步**\n确定一项成功指标和停止条件，再邀请三人试用。")
    if "阶段 4/5" in note:
        return "我支持先试一周，保留原有流程。" if plan else "我支持试点，条件是随时可以退出。"
    if "阶段 3/5" in note:
        match = re.search(r"第 (\d+)/", note)
        turn = int(match.group(1)) if match else 1
        points = [
            ("先让同一组人各走一遍新旧流程，记录用时和遇到的问题。",
             "还要算上准备时间。把第一次使用和熟练后的结果分开比较。"),
            ("可以把准备工作也记入总时长，并让参与者在结束后给出反馈。",
             "有些人可能中途退出。退出原因也值得记录，否则反馈会偏向满意的人。"),
            ("我来整理退出原因，在下一次评审前列出需要修改的环节。",
             "扩展到更大的团队前，建议找另一组人独立复测，确认结果能否重现。"),
        ]
        return points[(turn - 1) % len(points)][0 if plan else 1]
    if "阶段 2/5" in note or "魔鬼代言人" in note:
        return ("只讨论风险容易拖延。先约三位试用者，看看哪里最难操作。" if plan else
                "样本太少，不能直接推广。至少邀请一位从没接触过这个流程的人。")
    return (f"围绕「{topic}」，我建议先定一个可观察的目标。可以用一周做小规模试验，"
            "每天记录一次结果，最后决定是否扩大范围。" if plan else
            f"我想先确认「{topic}」的判断标准。现在的做法耗时多久？"
            "如果试过以后更慢，能否立刻切回原流程？")


def send(**fields) -> None:
    print(json.dumps({"jsonrpc": "2.0", **fields}), flush=True)


async def stream(rid: int, sid: str, text: str) -> None:
    reason = "end_turn"
    try:
        for i in range(0, len(text), 6):
            await asyncio.sleep(0.06)
            send(method="session/update", params={"sessionId": sid, "update": {
                "sessionUpdate": "agent_message_chunk",
                "content": {"type": "text", "text": text[i:i + 6]},
            }})
    except asyncio.CancelledError:
        reason = "cancelled"
    send(id=rid, result={"stopReason": reason})


async def agent(role: str) -> None:
    sid = f"demo-{role}"
    topic = "这项提议"
    task = None
    while raw := await asyncio.to_thread(sys.stdin.buffer.readline):
        msg = json.loads(raw)
        method, rid = msg.get("method"), msg.get("id")
        if method == "initialize":
            send(id=rid, result={"protocolVersion": 1, "agentCapabilities": {},
                                 "agentInfo": {"name": sid, "version": "1"}})
        elif method == "session/new":
            send(id=rid, result={"sessionId": sid})
        elif method == "session/prompt":
            prompt = msg["params"]["prompt"][0]["text"]
            body, _, note = prompt.partition("\n[主持人]\n")
            latest = body.rpartition("\n[你]\n")[2].strip() if "\n[你]\n" in body else ""
            if latest:
                topic = latest.splitlines()[0][:36]
            task = asyncio.create_task(stream(rid, sid, reply(role, topic, note)))
        elif method == "session/cancel":
            if task:
                task.cancel()
        elif rid is not None:
            send(id=rid, error={"code": -32601, "message": "演示角色不支持该操作"})


def prepare(root: Path) -> None:
    # server、Policy 和 Skills 各自按 __file__ 定位配置。只复制程序与网页，
    # 让所有模块在导入前就处于同一临时根目录，隔离本地配置、历史和技能库。
    source = Path(__file__).resolve().parent
    for pattern in ("demo.py", "room.py", "server.py", "core/*.py", "web/*.js", "web/*.css", "web/*.svg",
                    "web/index.html"):
        for path in source.glob(pattern):
            target = root / path.relative_to(source)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(path, target)
    agents = [
        {"id": role, "name": name + "（模拟）", "color": color, "permission": "deny",
         "model_hint": f"离线模板 · @{role}",
         "cmd": [sys.executable, "-I", "-S", "-B", str(root / "demo.py"), "--agent", role]}
        for role, (name, color) in ROLES.items()
    ]
    config = {
        "agents": agents, "cwd": ".", "home": str(root),
        "skills": {"enabled": False, "roots": ["./skills"]},
        "probe": {"enabled": False}, "bench": {"enabled": False},
        "agent_memory": {"auto_promote": False}, "policy": {"default_action": "deny"},
    }
    (root / "config.json").write_text(json.dumps(config), encoding="utf-8")
    index = root / "web" / "index.html"
    disabled = ("p14-agents-media.js", 'onclick="promoteMemory()"', 'onclick="reconnect()"')
    html = "\n".join(line for line in index.read_text(encoding="utf-8").splitlines()
                     if not any(key in line for key in disabled))
    html = html.replace("<body>", '<body data-demo="true">')
    html = html.replace("<h1>ACP Room</h1>", "<h1>ACP Room · 离线演示</h1>")
    html = html.replace("对话已落盘，重启不会丢", "本次演示临时保存")
    html = html.replace('onclick="exportMd()"', 'onclick="location.href=\'/api/export.md\'"')
    index.write_text(html, encoding="utf-8")


READ = {"/", "/api/state", "/api/channels", "/api/agents", "/api/history", "/api/audit",
        "/api/options", "/api/skills", "/api/health", "/api/perf", "/api/bench", "/api/export.md"}
WRITE = {"/api/say", "/api/run", "/api/discuss", "/api/stop", "/api/clear"}
MESSAGES = ("say", "run", "discuss", "stop", "clear", "export", "order", "sync", "ping")


def demo_app(app):
    """HTTP 和 WebSocket 分别限制入口。禁止增删角色、切换配置、探测模型或写入个人记忆。"""
    from fastapi.responses import JSONResponse

    async def limited(scope, receive, send_event):
        path = scope.get("path", "")
        if scope["type"] == "http":
            read = scope["method"] == "GET" and (path in READ or path.startswith("/static/"))
            write = scope["method"] == "POST" and path in WRITE
            if not (read or write):
                denied = JSONResponse({"ok": False, "error": "离线演示不支持该操作"}, status_code=403)
                return await denied(scope, receive, send_event)
        if scope["type"] == "websocket":
            if path != "/ws":
                return await send_event({"type": "websocket.close", "code": 1008})

            async def permitted():
                while True:
                    event = await receive()
                    if event["type"] != "websocket.receive":
                        return event
                    try:
                        msg = json.loads(event.get("text") or "")
                    except (ValueError, RecursionError):
                        continue
                    if isinstance(msg, dict) and msg.get("type") in MESSAGES:
                        return event
                    notice = {"type": "notice", "text": "离线演示不支持该操作"}
                    await send_event({"type": "websocket.send", "text": json.dumps(notice)})

            return await app(scope, permitted, send_event)
        return await app(scope, receive, send_event)

    return limited


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8771)
    parser.add_argument("--agent", choices=ROLES, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.agent:
        asyncio.run(agent(args.agent))
        return
    if not 1 <= args.port <= 65535:
        parser.error("端口须在 1 到 65535 之间")

    import uvicorn

    with tempfile.TemporaryDirectory(prefix="acp-room-demo-") as folder:
        root = Path(folder).resolve()
        prepare(root)
        sys.path.insert(0, str(root))
        from server import app

        print(f"离线演示 http://127.0.0.1:{args.port}  按 Ctrl+C 退出", file=sys.stderr)
        uvicorn.run(demo_app(app), host="127.0.0.1", port=args.port, log_level="warning")


if __name__ == "__main__":
    main()
