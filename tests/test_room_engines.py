"""B1 引擎接入 —— 一台坏了不该拖住整场。

这里锁的都是**已经存在的坏行为**，不是假想防御：

1. `AcpAgent.prompt()` 里有一句「进程不在就自动重启」。所以连接失败的 agent
   留在名册里 = **每一轮都重新 spawn 一次**，`npx` 冷启动几十秒，
   四人里坏一个就整场卡在那个人身上，而且一条错误都不会少。
2. 图片是无条件发的。适配器声明 `promptCapabilities.image` 不为 true 时，
   表现不是报错，是**模型看不见图还照样答** —— 人以为它看了。
"""

import asyncio
import time

from core.agent import AcpError, AcpStalled
from core.engines import READY, UNAVAILABLE, Engine
from tests.test_room_pacing import wired_room


class Recording:
    """假 agent：记下有没有被 prompt 过。B1 的断言核心就是「没起进程」。"""

    def __init__(self, room, error=None):
        self.room = room
        self.error = error
        self.calls = 0
        self.cancelled = False
        self.info = {"agentInfo": {"name": "fake-acp", "version": "9.9.9"},
                     "agentCapabilities": {"promptCapabilities": {"image": True}}}
        self.session_id = "s-1"
        self.session_origin = "new"
        self.resume_error = ""

    async def prompt(self, prompt, timeout=None, images=None):
        self.calls += 1
        if self.error is not None:
            raise self.error
        self.room.streaming["pi"] = "我的看法是：先量一遍再说。"
        return {"stopReason": "end_turn", "usage": {"totalTokens": 3}}

    async def cancel(self):
        self.cancelled = True


def healthy_room(agents=("pi", "omp"), error=None):
    """一间「引擎都正常」的房子，只把 pi 的进程换成可记录的假件。"""
    r = wired_room(max_requests=0, max_wakes=0, max_executions=0)
    r.order = list(agents)
    r.specs = {a: r.specs.get(a) or _spec(a) for a in agents}
    rec = Recording(r, error=error)
    r.agents = {a: r.agents.get(a) for a in agents}
    r.agents["pi"] = rec
    r.notices = []
    # snapshot() 要读的两样（假房间里没有）
    r.cwd = "."
    r.store.dir = "."
    r.opts.brief = lambda: {}

    async def broadcast(msg, *a, **kw):
        r.notices.append(msg)

    r.broadcast = broadcast
    return r, rec


def _spec(aid):
    from core.agent import AgentConfig
    return AgentConfig(id=aid, name=aid.title(), cmd=["x"], cwd=".")


def with_blocks(r, images_out):
    """把附件层换成「给什么就转成什么」，好测图片那条路。"""
    r.attachments = type("A", (), {"to_acp_blocks": staticmethod(lambda metas: images_out)})()


META = [{"id": "a1", "mime": "image/png", "url": "x", "bytes": 1, "name": "a.png"}]
BLOCK = [{"type": "image", "mimeType": "image/png", "data": "AA"}]


# ---------- 名册 ----------

def test_坏掉的引擎不进自动名册():
    r = wired_room(max_requests=0, max_wakes=0, max_executions=0)
    now = time.monotonic()
    eng = Engine("claude").became_unavailable("找不到可执行文件: claude", now)
    eng.became_unavailable("找不到可执行文件: claude", now)   # 第 2 次才进冷却
    r.engines["claude"] = eng
    assert [a for a, _ in r._roster()] == ["pi", "omp", "codex"]
    assert [a for a, _ in r._offline()] == ["claude"]


def test_第一次失败不把它摘出名册():
    """瞬时故障（网断一下、npx 慢）罚 0 秒 = 下一轮照常试。

    这条和上面那条是一对：摘出去的是「连着坏」的，不是「坏过一次」的。
    """
    r = wired_room(max_requests=0, max_wakes=0, max_executions=0)
    r.engines["claude"] = Engine("claude").became_unavailable("超时了一下", time.monotonic())
    assert "claude" in [a for a, _ in r._roster()]
    assert r._offline() == []


def test_冷却到点它自己回到名册():
    """一次偶发失败不能把这台永久摘掉——到点必须放回名册再试，不用人点重连。"""
    r = wired_room(max_requests=0, max_wakes=0, max_executions=0)
    now = time.monotonic()
    eng = Engine("omp").became_unavailable("npx 拉包超时", now)
    eng.became_unavailable("npx 拉包超时", now)      # 第 2 次 → 罚 30s
    r.engines["omp"] = eng
    assert [a for a, _ in r._roster()] == ["pi", "claude", "codex"]
    eng.retry_at = time.monotonic() - 1              # 当作冷却已经走完
    assert "omp" in [a for a, _ in r._roster()]


def test_跳过谁要在场面上说得出原因():
    """沉默地少一个人，人只会以为是它不想说。"""
    r, _ = healthy_room(agents=("pi", "omp"))
    now = time.monotonic()
    eng = Engine("omp").became_unavailable("未登录", now)
    eng.became_unavailable("未登录", now)
    r.engines["omp"] = eng
    asyncio.run(r._free_session(note="聊两句", initiator="person",
                                rounds=1, opening_ids=["pi"]))
    rows = r.audit.events("engine_offline")
    assert [x["agent"] for x in rows] == ["omp"]
    assert "未登录" in rows[0]["rule"] and "自动重试" in rows[0]["rule"]
    warns = [n["text"] for n in r.notices if n.get("type") == "notice"]
    assert any("本场跳过" in t and "Omp" in t for t in warns)


# ---------- 冷却没到时不重新起进程 ----------

def test_冷却没到不prompt不起进程():
    r, rec = healthy_room()
    eng = Engine("pi").became_unavailable("管道断了", time.monotonic())
    eng.became_unavailable("管道断了", time.monotonic())   # 第 2 次 → 还在 30s 冷却里
    r.engines["pi"] = eng
    turn = asyncio.run(r._execute("pi", "你怎么看"))
    assert rec.calls == 0                       # 关键：一次都没 prompt，没起进程
    assert turn.status == "error" and "连不上" in turn.text
    assert r.audit.events("engine_skip")
    assert r.run_counts.requests == 0           # 也没算进整场请求预算


def test_一轮acp失败之后下一轮不再空跑():
    """第 1 次失败罚 0 秒（可能只是断了一下），第 2 次才进冷却 —— 只多花一轮，不是每轮。"""
    r, rec = healthy_room(error=AcpError("Cannot call write after a stream was destroyed"))
    asyncio.run(r._execute("pi", "第一句"))
    assert rec.calls == 1
    assert r.engines["pi"].state == UNAVAILABLE and r.engines["pi"].fails == 1

    asyncio.run(r._execute("pi", "第二句"))      # 冷却已走完（第 1 次罚 0），允许再试
    assert rec.calls == 2 and r.engines["pi"].fails == 2

    asyncio.run(r._execute("pi", "第三句"))      # 现在在 30s 冷却里，不该再起进程
    assert rec.calls == 2


def test_说得出为什么坏了():
    r, _ = healthy_room(error=AcpError("未登录"))
    asyncio.run(r._execute("pi", "随便"))
    assert "未登录" in r.engines["pi"].last_error
    assert "未登录" in r.status["pi"]


# ---------- 两种病不能混 ----------

def test_超时与卡死不把引擎判死():
    """那是「它还活着但这轮不答」，按坏引擎处理 = 一次慢回答罚它几分钟。"""
    r, rec = healthy_room()

    async def slow(prompt, timeout=None, images=None):
        rec.calls += 1
        raise asyncio.TimeoutError()

    rec.prompt = slow
    asyncio.run(r._execute("pi", "慢一点"))
    assert r.engines["pi"].state != UNAVAILABLE

    async def stalled(prompt, timeout=None, images=None):
        rec.calls += 1
        raise AcpStalled("pi", 61, 60)

    rec.prompt = stalled
    asyncio.run(r._execute("pi", "卡住"))
    assert r.engines["pi"].state != UNAVAILABLE


def test_正常说完会洗回可用并留住上次的错():
    r, rec = healthy_room(error=AcpError("未登录"))
    asyncio.run(r._execute("pi", "坏了"))
    assert r.engines["pi"].state == UNAVAILABLE
    rec.error = None
    asyncio.run(r._execute("pi", "好了"))
    eng = r.engines["pi"]
    assert eng.state == READY and eng.fails == 0
    assert eng.last_error == "未登录"          # 恢复之后仍是排查间歇掉线的唯一线索


# ---------- 能力 ----------

def test_不收图的引擎不发图但要说出来():
    r, _ = healthy_room()
    r.engines["pi"] = Engine("pi").became_ready(
        {"agentCapabilities": {"promptCapabilities": {"image": False}}})
    r._pending_images = lambda aid: META
    with_blocks(r, BLOCK)
    _, sent = asyncio.run(r._prepare("pi", "看图"))
    assert sent == []
    warns = [n["text"] for n in r.notices if n.get("type") == "notice"]
    assert any("没发给它" in t for t in warns)
    rows = r.audit.events("engine_capability")
    assert rows and rows[0]["decision"] == "deny"


def test_没探测过的引擎照发图():
    """不能因为「我们还没问过它」就丢内容——丢内容比多一次报错难查。"""
    r, _ = healthy_room()
    r._pending_images = lambda aid: META
    with_blocks(r, BLOCK)
    _, sent = asyncio.run(r._prepare("pi", "看图"))
    assert len(sent) == 1


def test_能力进快照给界面用():
    r, _ = healthy_room(agents=("pi",))
    r.engines["pi"] = Engine("pi").became_ready(
        {"agentInfo": {"name": "pi-acp", "version": "0.0.34"},
         "agentCapabilities": {"sessionCapabilities": {"resume": {}}}})
    one = [a for a in r.snapshot()["agents"] if a["id"] == "pi"][0]
    assert one["engine"]["adapter"] == "pi-acp"
    assert one["engine"]["caps"]["resume"] is True     # 空对象也算支持
