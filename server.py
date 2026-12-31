"""平台后端：FastAPI + WebSocket。

    python server.py            # http://127.0.0.1:8770
    python server.py --port 9000 --reload-agents

只做三件事：把房间状态推给前端、收前端指令、把指令翻译成 ACP 调用。
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.responses import HTMLResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ValidationError

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from core.agent_admin import AgentError, remove_agent, probe, upsert_agent, validate_spec  # noqa: E402
from core.agent_admin import PRESETS as AGENT_PRESETS  # noqa: E402
from core.attachments import AttachmentError  # noqa: E402
# 别名是因为 `/api/perf` 里也有一个叫 `summary` 的局部变量（那是性能汇总），
# 两者同名会让人读错作用域。
from core.channels import from_config, summary as channels_summary  # noqa: E402
from core.gui_log import log  # noqa: E402
# 别名是因为端点函数自己叫 perf()，直接 `from core import perf` 会被遮住。
from core import agent_admin, jobs, worktrees
from core import perf as perf_  # noqa: E402
from core.model_probe import ModelProber  # noqa: E402
from room import Room  # noqa: E402


def _channel_from_argv(argv: list[str]) -> str:
    """启动时进哪间房；没写就回空串，`core.channels.find` 把空当成"第一间"。

    为什么不在 `main()` 里 argparse 之后再取：`ROOM` 是模块级的（所有端点直接引用它），
    import 那一刻房间就必须是定的。
    """
    for i, a in enumerate(argv):
        if a.startswith("--channel="):
            return a.split("=", 1)[1]
        if a == "--channel" and i + 1 < len(argv):
            return argv[i + 1]
    return ""


try:
    ROOM = Room(ROOT, _channel_from_argv(sys.argv[1:]))
except (KeyError, ValueError) as exc:
    raise SystemExit(f"房间配置错误：{exc}") from exc

_PROBER = ModelProber(ROOT)
_posting = asyncio.Lock()
_team_lock = asyncio.Lock()


@asynccontextmanager
async def lifespan(app: FastAPI):
    log(f"启动：房间 {ROOM.channel.id}，成员 {len(ROOM.agents)} 位")

    ROOM.connect_background(delay=0.3)
    try:
        yield
    finally:
        await ROOM.close()


app = FastAPI(title="ACP Room", lifespan=lifespan)

# 静态文件：web/ 目录下的 css/js/图片。index.html 由下面路由单独返回。
# 注意：StaticFiles 默认不发 Cache-Control，浏览器就按"修改时间×10%"启发式缓存，
# 前端改完刷新看不到（2026-11-03 实际踩到：p3-skills.js 改了半小时还显示旧版）。
# 这里统一加 no-cache —— 带 etag 回源，没变就是 304，不会拖慢。
class NoCacheStatic(StaticFiles):
    async def get_response(self, path, scope):
        resp = await super().get_response(path, scope)
        resp.headers["Cache-Control"] = "no-cache"
        return resp


app.mount("/static", NoCacheStatic(directory=str(ROOT / "web")), name="static")


class ChannelRequest(BaseModel):
    # 旧客户端没有这个字段，仍然操作当前房间。
    channel_id: str | None = None


class SayBody(ChannelRequest):
    text: str
    speakers: list[str] | None = None
    rounds: int = 1
    auto: bool = True       # 说完之后是否让 agents 自动轮流回
    images: list[dict] = []          # [{id}]，先经 /api/upload 落盘

class AgentBody(BaseModel):
    id: str
    name: str = ""
    cmd: list[str] | str = []
    color: str = ""
    model_hint: str = ""
    permission: str = "ask"
    # 人格三件套。留空就不写进 config.json ——既保留 core/persona.py 的内置默认，
    # 也不会在"重加一个已有 agent"时把它原来的人格抹掉（upsert 是合并语义）。
    role: str = ""
    tag: str = ""
    style: str = ""


class ProbeBody(BaseModel):
    cmd: list[str] | str = []

class RunBody(ChannelRequest):
    speakers: list[str] | None = None
    rounds: int = 1
    note: str = ""


class PermBody(ChannelRequest):
    id: str
    optionId: str


class DiscussBody(ChannelRequest):
    topic: str
    method: str = "standard"
    max_rounds: int = 4
    max_tokens: int = 200_000
    speakers: list[str] | None = None


class OptionBody(BaseModel):
    agent: str
    configId: str
    value: str


class PromoteBody(BaseModel):
    agents: list[str] | None = None


class ChannelBody(BaseModel):
    id: str


@app.get("/", response_class=HTMLResponse)
async def index() -> str:
    return (ROOT / "web" / "index.html").read_text(encoding="utf-8")


@app.get("/api/channels")
async def channels() -> JSONResponse:
    """有哪些房间、各自带哪些人。

    每次现读 `config.json`，而不是从当前房间里拿：往配置里加一间新房之后，
    人应该能直接切过去，而不是先重启一次服务再看见它。
    名册里点了不存在的人照样列出来（`warn`），配置写错要当场看得见。
    """
    try:
        cfg = json.loads((ROOT / "config.json").read_text(encoding="utf-8-sig"))
    except OSError as exc:
        return JSONResponse({"ok": False, "error": f"读不到配置：{exc}"}, status_code=500)
    chs = from_config(cfg)
    return JSONResponse({
        "ok": True,
        "current": ROOM.channel.id,
        "rooms": channels_summary(chs, [a["id"] for a in cfg.get("agents") or []]),
    })


@app.post("/api/channel")
async def switch_channel(body: ChannelBody) -> JSONResponse:
    """换一间房：停掉这间的 agent 进程，起那间的。

    为什么不是"同一批进程换个名册"：一间房的 `cwd`、会话、单轮上限都挂在进程上，
    换房不换进程 = 上一间的会话继续出现在这一间的历史里，那是串房间。
    老 `npx` 冷启动要几十秒，所以连接放后台，页面先用起来。
    """
    global ROOM
    if ROOM.closing or _posting.locked() or _team_lock.locked():
        return JSONResponse({"ok": False, "error": "正在切换房间或发送消息，请稍后重试"},
                            status_code=409)
    if ROOM.busy:
        return JSONResponse({"ok": False, "error": "这一场还在跑，先停再换房间"},
                            status_code=409)
    try:
        nxt = Room(ROOT, body.id)
    except (KeyError, ValueError) as exc:
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
    if nxt.channel.id == ROOM.channel.id:
        nxt.store.close()
        return JSONResponse({"ok": True, "channel": nxt.channel.id, "changed": False})
    old = ROOM
    await old.close()                 # 先把上一间的进程停掉，否则会留着两套 agent 在跑
    nxt.perm_seq = old.perm_seq       # 旧标签页迟到的 HTTP 审批不能撞上新房的请求编号
    ROOM = nxt
    nxt.connect_background()
    log(f"[房间] 切到 {nxt.channel.id}：{list(nxt.specs)}，历史在 data/{nxt.dir_name}")
    # 其它标签页也必须脱离旧房间，重连后以新房间快照为准。
    for peer in tuple(old.sockets):
        try:
            await peer.close(code=1012)
        except (RuntimeError, OSError):
            pass
    return JSONResponse({"ok": True, "channel": nxt.channel.id, "changed": True})


@app.get("/api/state")
async def state(summary: int = 0) -> JSONResponse:
    return JSONResponse(ROOM.snapshot(include_turns=not summary))


_ROOM_CHANGED = {"ok": False, "error": "房间已切换，请确认当前房间后重试"}


def _room_changed(room: Room, channel_id: str | None) -> bool:
    return room.closing or (channel_id is not None and channel_id != room.channel.id)


async def submit_message(room: Room, body: SayBody) -> dict:
    if _room_changed(room, body.channel_id):
        return _ROOM_CHANGED
    # 在记录正文之前检查全部附件。缺了一张就保留草稿，避免出现只发出文字的半条消息。
    atts = []
    for image in body.images:
        aid = str(image.get("id") or "")
        if not room.attachments.path_of(aid):
            return {"ok": False, "error": "图片已失效，请重新上传后再发送"}
        atts.append({"id": aid, "name": str(image.get("name") or "")[:80],
                     "url": f"/api/attachment/{aid}"})
    if _team_lock.locked():
        return {"ok": False, "error": "正在添加成员，请稍后发送"}
    if not body.text.strip() and not atts:
        return {"ok": False, "error": "请输入消息"}
    # 落盘到广播结束算一次提交。这段时间不能切房，广播前已在发言的也不能自动重开。
    busy = room.busy
    async with _posting:
        if room.closing:
            return _ROOM_CHANGED
        await room.say_human(body.text, attachments=atts)
        reply = {"ok": True}
        if body.auto:
            if not room.agents:
                reply["notice"] = "消息已记录。请先添加 agent，再开始对话。"
            elif busy or room.busy:
                reply["notice"] = "当前发言已记录，未重复启动新一轮。"
            else:
                room.start_background(body.speakers, body.rounds)
        await room.push_state()
        return reply


@app.post("/api/say")
async def say(body: SayBody) -> JSONResponse:
    reply = await submit_message(ROOM, body)
    if reply is _ROOM_CHANGED:
        return JSONResponse(reply, status_code=409)
    return JSONResponse(reply, status_code=200 if reply["ok"] else 400)


@app.post("/api/run")
async def run(body: RunBody) -> JSONResponse:
    if _room_changed(ROOM, body.channel_id):
        return JSONResponse(_ROOM_CHANGED, status_code=409)
    if ROOM.busy or _team_lock.locked():
        return JSONResponse({"ok": False, "error": "已经在跑了"}, status_code=409)
    ROOM.start_background(body.speakers, body.rounds, body.note)
    return JSONResponse({"ok": True})


@app.post("/api/stop")
async def stop() -> JSONResponse:
    await ROOM.stop()
    return JSONResponse({"ok": True})


@app.post("/api/permission")
async def permission(body: PermBody) -> JSONResponse:
    if _room_changed(ROOM, body.channel_id):
        return JSONResponse(_ROOM_CHANGED, status_code=409)
    ok = ROOM.resolve_permission(body.id, body.optionId)
    return JSONResponse({"ok": ok})


@app.post("/api/reconnect")
async def reconnect() -> JSONResponse:
    if ROOM.busy or _team_lock.locked():
        return JSONResponse({"ok": False, "error": "正在停止或切换房间，请稍后重试"}, status_code=409)
    ROOM.connect_background()
    return JSONResponse({"ok": True})


@app.post("/api/discuss")
async def discuss(body: DiscussBody) -> JSONResponse:
    """走阶段协议跑一场讨论，而不是简单轮流说话。"""
    from core.discussion import Budget

    room = ROOM
    if _room_changed(room, body.channel_id):
        return JSONResponse(_ROOM_CHANGED, status_code=409)
    if room.busy or _team_lock.locked():
        return JSONResponse({"ok": False, "error": "已经在跑了"}, status_code=409)
    if not body.topic.strip():
        return JSONResponse({"ok": False, "error": "请输入议题"}, status_code=400)
    speakers = [a for a in (body.speakers or room.order) if a in room.agents]
    if not speakers:
        return JSONResponse({"ok": False, "error": "没有可用的讨论成员"}, status_code=400)
    room.disc.method = body.method
    room.disc.budget = Budget(max_rounds=body.max_rounds, max_tokens=body.max_tokens)

    async def go() -> None:
        await room.say_human(body.topic)
        await room.disc.run(body.topic, speakers)

    room.task = asyncio.create_task(go())
    return JSONResponse({"ok": True, "speakers": speakers, "method": body.method})


@app.get("/api/options")
async def options() -> JSONResponse:
    return JSONResponse(ROOM.opts.snapshot())


@app.post("/api/options")
async def set_option(body: OptionBody) -> JSONResponse:
    room = ROOM
    agent = room.agents.get(body.agent)
    if not agent:
        return JSONResponse({"ok": False, "error": "没有这个 agent"}, status_code=404)
    # 正在发言时切换会和 prompt 抢同一个会话（set_config_option 是会话级操作），
    # 直接拒掉，让前端等这一轮结束。
    if agent.busy:
        return JSONResponse({"ok": False, "error": f"{body.agent} 正在发言，等这一轮结束再切"},
                            status_code=409)
    try:
        entry = await room.opts.set_option(agent, body.configId, body.value)
    except Exception as exc:  # noqa: BLE001
        return JSONResponse({"ok": False, "error": f"{type(exc).__name__}: {exc}"},
                            status_code=500)
    await room.push_state()
    return JSONResponse({"ok": True, "entry": entry})


@app.get("/api/models/probe")
async def models_probe(agent: str = "codex") -> JSONResponse:
    """P14 批量模型真伪巡检。并发探测 agent 的所有模型选项，缓存 5 分钟。"""
    opts = ROOM.opts.for_agent(agent)
    model_entry = opts.model_entry
    models: list[str] = []
    if model_entry:
        models = [o["value"] for o in (model_entry.get("options") or []) if o.get("value")]
    result = await _PROBER.probe(agent, models)
    return JSONResponse(result)


@app.get("/api/skills")
async def skills() -> JSONResponse:
    return JSONResponse({"catalog": ROOM.skills.catalog(),
                         "broken": ROOM.skills.broken_count})


@app.get("/api/policy")
async def policy() -> JSONResponse:
    """当前生效的策略表 + 命中计数。自检用：闸门到底在不在跑，看这里。"""
    return JSONResponse(ROOM.policy.effective_config())


@app.post("/api/policy/reload")
async def policy_reload() -> JSONResponse:
    """改完 config.json 的 policy 块后不用重启。坏规则以 warnings 返回。"""
    ROOM.policy.configure()
    return JSONResponse({"ok": True, "policy": ROOM.policy.effective_config()})


@app.get("/api/agents")
async def agents() -> JSONResponse:
    return JSONResponse([
        {"id": s.id, "name": s.name, "cmd": s.cmd, "model_hint": s.model_hint,
         "permission": s.permission, "color": s.color}
        for s in ROOM.specs.values()
    ])


@app.get("/api/agent-presets")
async def agent_presets() -> JSONResponse:
    """常见 ACP agent 的一键预设。命令抄自 vendor/acpx/src/agent-registry.ts。"""
    return JSONResponse(AGENT_PRESETS)


@app.post("/api/upload")
async def upload(body: dict) -> JSONResponse:
    """收一张图，落盘，返回 {id, mime, bytes, url}。

    前端先上传拿到 id，再在 /api/say 里带上 images:[{id}]。
    分两步是为了：正文与图片分离（turns.jsonl 里永远只存 id），
    以及同一张图重传时按内容哈希自动去重。
    """
    data = body.get("data") or ""
    name = str(body.get("name") or "")
    if not data:
        return JSONResponse({"ok": False, "error": "没有收到图片内容"}, status_code=400)
    try:
        info = ROOM.attachments.save(data, name)
    except AttachmentError as exc:
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
    log(f"[upload] {info['id']} {info['mime']} {info['bytes']}B")
    return JSONResponse({"ok": True, **info})


@app.get("/api/attachment/{aid}")
async def attachment(aid: str) -> Response:
    """按 id 取原图。id 只接受 16 位十六进制，路径由 id + 白名单扩展名拼出。"""
    got = ROOM.attachments.read(aid)
    if not got:
        return JSONResponse({"error": "not found"}, status_code=404)
    raw, mime = got
    return Response(content=raw, media_type=mime,
                    headers={"Cache-Control": "public, max-age=31536000, immutable"})


class TeamBody(ChannelRequest):
    agents: list[AgentBody]
    cwd: str = ""


class Assignment(BaseModel):
    agent: str
    task: str


class JobBody(ChannelRequest):
    cwd: str | None = None
    title: str
    mode: str = "relay"
    assignments: list[Assignment]
    isolated: bool = False
    base: str = ""


def _in_use():
    return JSONResponse({"ok": False, "error": "房间正在运行或添加成员，请稍后重试"}, status_code=409)


@app.get("/api/team/presets")
async def team_presets() -> JSONResponse:
    room = ROOM
    return JSONResponse({
        "channel_id": room.channel.id, "cwd": room.cwd,
        "agents": await asyncio.to_thread(agent_admin.preset_choices),
        "existing": agent_admin.existing_ids(room),
        "can_set_cwd": agent_admin.can_set_cwd(room),
    })


@app.post("/api/team")
async def team_add(body: TeamBody) -> JSONResponse:
    room = ROOM
    if _room_changed(room, body.channel_id):
        return JSONResponse(_ROOM_CHANGED, status_code=409)
    if room.busy or _team_lock.locked() or _posting.locked():
        return _in_use()
    async with _team_lock:
        result = await agent_admin.add_team(room, [a.model_dump() for a in body.agents], body.cwd)
        await room.push_state()
        return JSONResponse(result, status_code=200 if result["ok"] else 400)


@app.post("/api/jobs")
async def start_job(body: JobBody) -> JSONResponse:
    room = ROOM
    if _room_changed(room, body.channel_id):
        return JSONResponse(_ROOM_CHANGED, status_code=409)
    if room.busy or _team_lock.locked() or _posting.locked():
        return _in_use()
    if body.cwd is not None and body.cwd != room.cwd:
        return JSONResponse({"ok": False, "error": "工作目录已变更，请重新核对作业"}, status_code=409)
    isolated = body.isolated or body.mode == "race"
    if isolated:
        info = await asyncio.to_thread(worktrees.inspect_repo, room.cwd)
        if not info["available"]:
            return JSONResponse({"ok": False, "error": info["reason"]}, status_code=400)
        if info["head"] != body.base:
            return JSONResponse({"ok": False, "error": "Git 基线已变化，请刷新后确认"}, status_code=409)
        if room is not ROOM or _room_changed(room, body.channel_id):
            return JSONResponse(_ROOM_CHANGED, status_code=409)
        if room.busy or _team_lock.locked() or _posting.locked():
            return _in_use()
    try:
        job = jobs.plan(room, body.title, body.mode, [a.model_dump() for a in body.assignments],
                        isolated=isolated, base=body.base)
        jobs.start(room, job)
    except ValueError as exc:
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
    except OSError:
        return JSONResponse({"ok": False, "error": "无法保存作业，请检查房间数据目录"}, status_code=500)
    return JSONResponse({"ok": True, "job": job})


@app.get("/api/jobs")
async def latest_job(channel_id: str | None = None) -> JSONResponse:
    if _room_changed(ROOM, channel_id):
        return JSONResponse(_ROOM_CHANGED, status_code=409)
    return JSONResponse({"job": jobs.details(ROOM)})


@app.get("/api/jobs/report.md")
async def job_report(job_id: str, channel_id: str | None = None) -> Response:
    if _room_changed(ROOM, channel_id) or not ROOM.job or ROOM.job["id"] != job_id:
        return JSONResponse({"error": "作业已更新，请重新打开最新作业"}, status_code=409)
    report = jobs.report(jobs.details(ROOM))
    return _download(report, job_id, "md")


@app.get("/api/jobs/history")
async def job_history(channel_id: str | None = None) -> JSONResponse:
    if _room_changed(ROOM, channel_id):
        return JSONResponse(_ROOM_CHANGED, status_code=409)
    return JSONResponse({"jobs": jobs.history(ROOM)}, headers={"Cache-Control": "no-store"})


@app.get("/api/jobs/{job_id}")
async def job_by_id(job_id: str, channel_id: str | None = None) -> JSONResponse:
    if _room_changed(ROOM, channel_id):
        return JSONResponse(_ROOM_CHANGED, status_code=409)
    job = jobs.find_job(ROOM, job_id)
    if not job:
        return JSONResponse({"error": "未找到这份作业"}, status_code=404)
    return JSONResponse({"job": jobs.details(ROOM, job)}, headers={"Cache-Control": "no-store"})


@app.get("/api/jobs/{job_id}/report.md")
async def historical_report(job_id: str, channel_id: str | None = None) -> Response:
    if _room_changed(ROOM, channel_id):
        return JSONResponse(_ROOM_CHANGED, status_code=409)
    job = jobs.find_job(ROOM, job_id)
    if not job:
        return JSONResponse({"error": "未找到这份作业"}, status_code=404)
    return _download(jobs.report(jobs.details(ROOM, job)), job_id, "md")


def _download(data: str | bytes, job_id: str, extension: str) -> Response:
    suffix = job_id if len(job_id) == 32 and job_id.isascii() and job_id.isalnum() else "export"
    media = "text/markdown" if extension == "md" else "application/octet-stream"
    return Response(data, media_type=media, headers={
        "Content-Disposition": f'attachment; filename="job-{suffix}.{extension}"',
        "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"})


@app.get("/api/workspace")
async def workspace_info(channel_id: str | None = None) -> JSONResponse:
    room = ROOM
    if _room_changed(room, channel_id):
        return JSONResponse(_ROOM_CHANGED, status_code=409)
    info = await asyncio.to_thread(worktrees.inspect_repo, room.cwd)
    return JSONResponse({**info, "cwd": room.cwd, "channel_id": room.channel.id},
                        headers={"Cache-Control": "no-store"})


def _workspace_item(room, job_id: str, aid: str):
    job = jobs.find_job(room, job_id)
    if not job or not job.get("isolated") or job["cwd"] != room.cwd:
        return None, None
    item = next((a for a in job["assignments"] if a["agent"] == aid and a.get("workspace")), None)
    return job, item


@app.get("/api/jobs/{job_id}/workspaces/{agent}/{action}")
async def workspace_changes(job_id: str, agent: str, action: str, channel_id: str | None = None) -> Response:
    room = ROOM
    if _room_changed(room, channel_id):
        return JSONResponse(_ROOM_CHANGED, status_code=409)
    job, item = _workspace_item(room, job_id, agent)
    if not item or action not in ("diff", "patch"):
        return JSONResponse({"error": "当前房间找不到该工作树"}, status_code=404)
    try:
        operation = worktrees.patch if action == "patch" else worktrees.diff
        payload = await asyncio.to_thread(operation, room.cwd, item["workspace"])
    except worktrees.WorkspaceError as exc:
        return JSONResponse({"error": str(exc)}, status_code=409)
    if room is not ROOM or _room_changed(room, channel_id):
        return JSONResponse(_ROOM_CHANGED, status_code=409)
    if action == "patch":
        if not payload:
            return JSONResponse({"error": "当前工作树没有可下载的改动"}, status_code=409)
        return _download(payload, job_id, "patch")
    return JSONResponse(payload, headers={"Cache-Control": "no-store"})


class RevisionBody(ChannelRequest):
    agent: str
    feedback: str


@app.post("/api/jobs/{job_id}/revise")
async def revise_job(job_id: str, body: RevisionBody) -> JSONResponse:
    room = ROOM
    if _room_changed(room, body.channel_id):
        return JSONResponse(_ROOM_CHANGED, status_code=409)
    if room.busy or _posting.locked() or _team_lock.locked():
        return _in_use()
    previous, item = _workspace_item(room, job_id, body.agent)
    if not item:
        return JSONResponse({"ok": False, "error": "原工作树不可用"}, status_code=404)
    feedback = body.feedback.strip()
    if not 1 <= len(feedback) <= 2000:
        return JSONResponse({"ok": False, "error": "请填写 1 到 2000 字的修改意见"}, status_code=400)
    ws = item["workspace"]
    valid = await asyncio.to_thread(worktrees.validate, room.cwd, ws)
    if not valid:
        return JSONResponse({"ok": False, "error": "工作树不存在或分支已变化"}, status_code=409)
    if room is not ROOM or _room_changed(room, body.channel_id) or not jobs.find_job(room, job_id):
        return JSONResponse(_ROOM_CHANGED, status_code=409)
    if room.busy or _posting.locked() or _team_lock.locked():
        return _in_use()
    try:
        job = jobs.plan(room, previous["title"], "parallel", [item], isolated=True, base=ws["base"])
        job.update(revision_of=previous["id"], feedback=feedback)
        job["assignments"][0]["workspace"] = dict(ws)
        jobs.start(room, job)
    except ValueError as exc:
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
    except OSError:
        return JSONResponse({"ok": False, "error": "无法保存返修作业，请检查房间数据目录"}, status_code=500)
    return JSONResponse({"ok": True, "job": job})


@app.post("/api/agents/probe")
async def agents_probe(body: ProbeBody) -> JSONResponse:
    """只探活，不落地。前端"测试连接"按钮用。

    单独起一次性进程，不碰房间里正在用的实例——探活不能干扰正在进行的对话。
    """
    try:
        spec = validate_spec({"id": "probe", "cmd": body.cmd})
    except AgentError as exc:
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
    result = await probe(spec["cmd"], ROOM.cwd)
    return JSONResponse(result)


@app.post("/api/agents")
async def agents_add(body: AgentBody) -> JSONResponse:
    if ROOM.busy or _team_lock.locked():
        return _in_use()
    async with _team_lock:
        return await _add_one(body)


async def _add_one(body: AgentBody) -> JSONResponse:
    """添加/更新一个 agent。顺序：校验 -> 探活 -> 写 config.json -> 注册进房间。

    先探活再写文件：一个写错的命令如果先进了 config.json，下次重启整个房间都起不来，
    而人只会在日志里看到一行 Traceback。
    """
    try:
        spec = validate_spec(body.model_dump())
    except AgentError as exc:
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)

    room = ROOM
    if spec["id"] in room.specs:
        old = room.specs[spec["id"]]
        same = (old.cmd == spec["cmd"] and old.name == spec["name"]
                and old.permission == spec["permission"])
        if same:
            return JSONResponse({"ok": True, "action": "unchanged",
                                 "agent": {"id": spec["id"], "name": spec["name"]}})

    check = await probe(spec["cmd"], room.cwd)
    if room is not ROOM or room.closing:
        return JSONResponse({"ok": False, "error": "房间已切换，请在当前房间重新添加"},
                            status_code=409)
    if not check.get("ok"):
        return JSONResponse({"ok": False, "error": check.get("error", "探活失败"),
                             "probe": check}, status_code=400)

    try:
        action = upsert_agent(spec)
        room_action = await room.add_agent(spec)
    except (AgentError, OSError) as exc:
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=500)

    return JSONResponse({"ok": True, "action": room_action, "file": action,
                         "probe": check,
                         "agent": {"id": spec["id"], "name": spec["name"]}})


@app.delete("/api/agents/{aid}")
async def agents_remove(aid: str) -> JSONResponse:
    """摘掉一个 agent：先从房间移除进程，再从 config.json 删掉。

    顺序反过来（先删配置）会留下一个跑着的孤儿进程。
    """
    if ROOM.busy or _team_lock.locked():
        return _in_use()
    async with _team_lock:
        return await _remove_one(aid)


async def _remove_one(aid: str) -> JSONResponse:
    ok = await ROOM.remove_agent(aid)
    if not ok:
        return JSONResponse({"ok": False, "error": f"房间里没有 {aid}"}, status_code=404)
    try:
        remove_agent(aid)
    except AgentError as exc:
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=500)
    return JSONResponse({"ok": True, "removed": aid})


@app.get("/api/history")
async def history(limit: int = 0) -> JSONResponse:
    rows = await asyncio.to_thread(ROOM.store.load, limit=limit)
    return JSONResponse({"count": len(rows), "turns": rows})


@app.get("/api/perf")
async def perf(refresh: int = 0) -> JSONResponse:
    """各家的速度读数（中位数 / p90 / 最长），按**全体**算。

    为什么需要这个端点：界面上原来只报每家「最长一轮 Xs」，而那只是一个最大值。
    实测按全体 416 条算，Codex 的最长那轮 87.2s 只排第 124 位，它的中位数 26.7s
    反而比 Pi（30.3s）还快——「谁拖慢了房间」这个问题，拿 max 回答会答反。

    发言（turn_end）不写审计，所以光读审计会**系统性漏掉发言**：实测 416 条
    发言行只剩 53 条。`refresh=1` 时顺带读一次 turns.jsonl 把发言补进来
    （只在这个面板打开时读，不在每次状态广播时读）。
    """
    return await asyncio.to_thread(_perf_response, ROOM, refresh)


def _perf_response(room: Room, refresh: int) -> JSONResponse:
    rows = room.audit.query(limit=5000)
    if refresh:
        # 统计会多次遍历样本，只保留必要字段，不持有长对话的正文及图片。
        keys = ("agent", "speaker", "event", "ms", "ttft_ms")
        rows.extend({k: row.get(k) for k in keys} for row in room.store.iter_rows())
    # 端点名是 perf，所以这里不能写 `"agents": summarize(...)`——那会让
    # 前端拿到 data.agents.agents，两个同名键指向不同的东西（外层是读数汇总，
    # 内层才是每家一档）。名字分开：summary / per_agent。
    summary = perf_.summarize(rows, list(room.order))
    return JSONResponse({
        "summary": summary,
        "total_rows": len(rows),
        # 有 ttft_ms 的行数。老记录没这个字段，界面用它说明「首字」是从哪条记录开始的。
        "with_ttft": sum(1 for r in rows if r.get("ttft_ms")),
        "turns_ms": sum(1 for r in rows if r.get("event") == "turn_end" and r.get("ms")),
    })


@app.get("/api/memory")
async def memory(limit: int = 0) -> JSONResponse:
    """房间记住了哪些结论（G1）。只读 —— 写它的唯一入口是讨论的汇总阶段。

    为什么要露出来：注入是每个 agent 每轮都发生的事，出了偏差（记错、记串、
    该忘的没忘）从对话正文里根本看不出来，只能看它记住了什么。
    """
    rows = ROOM.memory.recent(limit)
    return JSONResponse({"count": len(rows), "entries": rows,
                         "injected_now": ROOM.memory.block(),
                         # G6：房间这份之外，各 agent 自己那份的现状。
                         # 每个落点的 path 必须回显：写进了哪个文件，
                         # 不看路径等于让人猜（而且各家落点根本不一样）。
                         "agent_memory": {
                             "auto": ROOM.agent_memory.auto,
                             "targets": ROOM.agent_memory.status()}})


@app.post("/api/memory/promote")
async def memory_promote(body: PromoteBody) -> JSONResponse:
    """G6：把房间的结论推进每个 agent 自己的长期记忆文件。

    这是**人按的按钮**，所以发起人固定是 person：闸门只拦 deny 类规则，
    不再向人二次要确认（刚点完按钮又弹一张卡片，等于没听懂这次点击）。
    自动路径由 `agent_memory.auto_promote` 控制，走完整闸门。

    生效时机是各 agent 的**下一次会话** —— instructions / memory store 在
    新会话加载，现在这场里那个活的 ACP session 不会因为写了文件就改变。
    """
    unknown = [a for a in (body.agents or []) if a not in ROOM.specs]
    if unknown:
        return JSONResponse({"ok": False, "error": f"名册里没有：{'、'.join(unknown)}"},
                            status_code=400)
    try:
        out = await ROOM.promote_memory(agents=body.agents or None, initiator="person")
    except Exception as exc:       # noqa: BLE001 - 写别人的文件失败要回话，不能 500 一片空白
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=500)
    return JSONResponse({"ok": True, "results": out})


@app.get("/api/bench")
async def bench() -> JSONResponse:
    """算力基准：每个 agent 所用模型的吞吐（tok/s）与上下文。

    立刻返回缓存，过期就顺便起一个后台刷新——绝不在请求里等（一次基准要十几秒）。
    首次调用可能返回空 rows + probing=true，前端下轮轮询就有数。
    """
    b = getattr(ROOM, "bench", None)
    if b is None:
        return JSONResponse({"enabled": False, "rows": [], "probing": False,
                             "hint": "bench 未接入"})
    b.ensure_background()
    return JSONResponse(b.snapshot())


@app.get("/api/health")
async def health() -> JSONResponse:
    """一屏看清房间到底什么状态。

    为什么需要：这些信息原本分散在 /api/state、/api/options、/api/audit、
    /api/agents 和三个日志文件里，要挨个 curl 才能拼出一张图。
    更关键的是，它会把“配置与实际不一致”这件事直接摆出来——
    比如 permission 写着 ask 但从来没生效过、mode 被限制在只读档。
    """
    import statistics

    room = ROOM
    turns = room.transcript
    agents_out = []
    for aid in room.order:
        spec = room.specs[aid]
        ag = room.agents[aid]
        mine = [t for t in turns if t.speaker == aid]
        ms = [t.ms for t in mine if t.ms]
        toks = [t.tokens for t in mine if t.tokens]
        # 当前配置项（mode / model / thinking 等）
        cur = {}
        try:
            snap = room.opts.for_agent(aid)
            for it in snap.items:
                cur[it["id"]] = it.get("currentValue")
        except Exception:  # noqa: BLE001
            pass
        agents_out.append({
            "id": aid,
            "name": spec.name,
            "color": spec.color,
            "connection": room.status.get(aid, "未知"),
            "permission": spec.permission,
            "model_hint": spec.model_hint,
            "config": cur,
            "turns": len(mine),
            "last_ms": mine[-1].ms if mine else 0,
            "avg_ms": int(statistics.mean(ms)) if ms else 0,
            "p50_ms": int(statistics.median(ms)) if ms else 0,
            "max_ms": max(ms) if ms else 0,
            "tokens_total": sum(toks),
            "busy": bool(getattr(ag, "busy", False)),
            "errors": sum(1 for t in mine if t.status != "ok"),
        })

    # 审计
    aud = {"enabled": False}
    au = _audit()
    if au is not None:
        try:
            rows, stats = await asyncio.to_thread(au.query_with_stats, limit=1)
            aud = {"enabled": True, **stats}
            aud["last_ts"] = rows[0].get("ts") if rows else None
        except Exception as exc:  # noqa: BLE001
            aud = {"enabled": True, "error": f"{type(exc).__name__}: {exc}"}

    # 讨论
    d = room.disc
    disc = {
        "running": room.running or room.stopping,
        "method": getattr(d, "method", "?"),
        "tokens_used": getattr(d, "tokens_used", 0),
        "rounds_traced": len(getattr(d, "trace", []) or []),
        "max_rounds": getattr(getattr(d, "budget", None), "max_rounds", 0),
    }

    # 数据落盘
    store_dir = room.store.dir
    files = {}
    for name in ("turns.jsonl", "audit.jsonl", "meta.json"):
        p = store_dir / name
        files[name] = p.stat().st_size if p.exists() else 0

    # 汇总告警：把真问题摆到明面上
    warnings = []
    for a in agents_out:
        if a["connection"] != "在线":
            warnings.append(f"{a['name']} 未连接：{a['connection']}")
        if a["errors"]:
            warnings.append(f"{a['name']} 有 {a['errors']} 轮非正常结束")
        if a["max_ms"] > 120000:
            warnings.append(f"{a['name']} 最慢一轮 {a['max_ms'] // 1000}s")
    if aud.get("enabled") and aud.get("total", 0) == 0:
        warnings.append("审计已接入但 0 条记录（可能从未触发工具调用）")
    if not aud.get("enabled"):
        warnings.append("审计未接入（core/audit.py 缺失）")

    return JSONResponse({
        "cwd": room.cwd,
        "room": room.store.dir.name,
        "running": room.running or room.stopping,
        "turns": len(turns),
        "agents": agents_out,
        "audit": aud,
        "discussion": disc,
        "files": files,
        "warnings": warnings,
    })


@app.get("/api/export")
async def export() -> JSONResponse:
    p = ROOM.export_markdown()
    return JSONResponse({"ok": True, "path": str(p), "bytes": p.stat().st_size})


@app.get("/api/export.md")
async def export_md_download():
    from fastapi.responses import FileResponse

    p = ROOM.export_markdown()
    return FileResponse(p, media_type="text/markdown", filename=p.name)


@app.post("/api/clear")
async def clear(channel_id: str | None = None) -> JSONResponse:
    if _room_changed(ROOM, channel_id):
        return JSONResponse(_ROOM_CHANGED, status_code=409)
    if ROOM.busy or _team_lock.locked() or _posting.locked():
        return _in_use()
    await ROOM.clear()
    return JSONResponse({"ok": True})


# ---------- P6 审计接缝（pi 接，codex 只负责 core/audit.py）----------
#
# P6 交付前后都可能有人调这两个端点，所以一律走 getattr 降级：
#   ROOM.audit 不存在 → 404 + enabled=false，前端显示占位而不是白屏。
# 这样 P7（claude 的前端）可以先做，不必等我接完。

def _audit():
    """拿到 P6 的 Audit 实例；没有就返回 None（不是抛异常）。"""
    return getattr(ROOM, "audit", None)


@app.get("/api/audit")
async def audit_query(limit: int = 200, agent: str | None = None,
                      event: str | None = None, since: float | None = None) -> JSONResponse:
    au = _audit()
    if au is None:
        return JSONResponse({"enabled": False, "rows": [], "stats": {},
                             "hint": "P6 审计未接入 core/audit.py"})
    combined = getattr(au, "query_with_stats", None)
    if combined is not None:
        # 大房间扫描日志时，WebSocket 和 ACP 消息仍要能及时处理。
        rows, stats = await asyncio.to_thread(
            combined, limit=limit, agent=agent, event=event, since=since
        )
    else:
        # 兼容只支持单独查询和统计的旧审计模块。
        try:
            rows = au.query(limit=limit, agent=agent, event=event, since=since)
        except TypeError:
            rows = au.query(limit=limit)
        stats = au.stats()
    return JSONResponse({"enabled": True, "count": len(rows), "rows": rows,
                         "stats": stats})


@app.get("/api/audit/export.md")
async def audit_export_md():
    from fastapi.responses import FileResponse

    au = _audit()
    if au is None:
        return JSONResponse({"ok": False, "error": "P6 审计未接入"}, status_code=404)
    p = au.export_md()
    return FileResponse(p, media_type="text/markdown", filename=p.name)


# ---------- P5 重置接缝（pi 接，claude 只负责 core/config_opts.py）----------

class ResetBody(BaseModel):
    agent: str
    configId: str


@app.post("/api/options/reset")
async def options_reset(body: ResetBody) -> JSONResponse:
    """清掉 state.json 里该 agent 的这一项，回到 agent 自己的默认值。

    配合 POST /api/reconnect 使用：清完重连，agent 会用它的原生默认。
    这是「用户点错了彻底回不去」的逃生口（见 P5）。
    """
    if body.agent not in ROOM.agents:
        return JSONResponse({"ok": False, "error": "没有这个 agent"}, status_code=404)
    fn = getattr(ROOM.opts, "reset_pref", None)
    if fn is None:
        return JSONResponse({"ok": False, "error": "P5 reset_pref 未实现"},
                            status_code=501)
    try:
        fn(body.agent, body.configId)
    except Exception as exc:  # noqa: BLE001
        return JSONResponse({"ok": False, "error": f"{type(exc).__name__}: {exc}"},
                            status_code=500)
    return JSONResponse({"ok": True, "agent": body.agent, "configId": body.configId,
                         "hint": "再调 POST /api/reconnect 让 agent 用回原生默认"})


@app.websocket("/ws")
async def ws(sock: WebSocket) -> None:
    room = ROOM
    await sock.accept()
    if ROOM is not room or room.closing:
        await sock.close(code=1012)
        return
    room.sockets.add(sock)
    try:
        initial = room.web_snapshot() if sock.query_params.get("updates") == "1" else room.snapshot()
        await sock.send_text(json.dumps(initial, ensure_ascii=False))
        del initial
        while True:
            raw = await sock.receive_text()
            try:
                msg = json.loads(raw)
            except json.JSONDecodeError:
                continue
            if not isinstance(msg, dict):
                continue
            if ROOM is not room or room.closing:
                await sock.close(code=1012)
                break
            kind = msg.get("type")
            if kind == "sync":
                await sock.send_text(json.dumps(room.web_snapshot(), ensure_ascii=False))
            elif kind in ("say", "run", "discuss"):
                try:
                    if kind == "say":
                        result = await submit_message(room, SayBody.model_validate(msg))
                        notice = result.get("notice") or result.get("error")
                    else:
                        response = (await run(RunBody.model_validate(msg)) if kind == "run"
                                    else await discuss(DiscussBody.model_validate(msg)))
                        notice = json.loads(response.body).get("error")
                except ValidationError:
                    notice = "消息格式有误，请检查内容与轮数"
                if notice:
                    await sock.send_text(json.dumps({"type": "notice", "text": notice},
                                                    ensure_ascii=False))
            elif kind == "stop":
                await room.stop()
            elif kind == "permission":
                room.resolve_permission(msg.get("id"), msg.get("optionId"))
            elif kind == "order":
                order = [a for a in (msg.get("order") or []) if a in room.agents]
                room.order = order or room.order
                await room.push_state()
            elif kind == "option":
                agent = room.agents.get(msg.get("agent"))
                if agent and agent.busy:
                    await sock.send_text(json.dumps(
                        {"type": "notice",
                         "text": f"{msg.get('agent')} 正在发言，等这一轮结束再切模型"},
                        ensure_ascii=False))
                elif agent:
                    try:
                        await room.opts.set_option(agent, msg.get("configId"),
                                                   msg.get("value"))
                        await room.push_state()
                    except Exception as exc:  # noqa: BLE001
                        await sock.send_text(json.dumps(
                            {"type": "notice", "text": f"切换失败：{exc}"}, ensure_ascii=False))
            elif kind == "clear":
                cleared = await clear(room.channel.id)
                if cleared.status_code != 200:
                    await sock.send_json({"type": "notice", "text": "请先停止任务再清空对话"})
            elif kind == "export":
                p = room.export_markdown()
                await sock.send_text(json.dumps(
                    {"type": "exported", "path": str(p), "bytes": p.stat().st_size},
                    ensure_ascii=False))
            elif kind == "ping":
                await sock.send_text(json.dumps({"type": "pong"}))
    except WebSocketDisconnect:
        pass
    except Exception as exc:  # noqa: BLE001
        log(f"ws 异常: {type(exc).__name__}: {exc}")
    finally:
        room.sockets.discard(sock)


def main() -> None:
    import uvicorn

    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=int(os.getenv("PORT", "8770")))
    ap.add_argument("--host", default="127.0.0.1")
    # 这个值在 `_channel_from_argv` 里就用掉了（房间是 import 期建的），
    # 这里注册一次只为让 `--help` 说得全、且不让 argparse 报"不认识"。
    ap.add_argument("--channel", default="")
    args = ap.parse_args()
    uvicorn.run(app, host=args.host, port=args.port, log_level="warning")


if __name__ == "__main__":
    main()
