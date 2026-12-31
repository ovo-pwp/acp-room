"""活动基看门狗（A2）：`AcpAgent._await_idle` 和 `AcpStalled`。

这里不起真进程——测的是「等待逻辑」本身：
什么时候判定静默、有活动就该往后推、绝对上限仍然兜底。
真 ACP 协议在 tests/test_session_resume.py 用 stub 进程测。

值得单列一个文件的原因：这一层的出错全都是「该掐的没掐、不该掐的掐了」，
而在界面上长得都和「网络慢」一样。
"""

import asyncio
import time

import pytest
from core.agent import AcpAgent, AcpStalled, AgentConfig


def _agent(idle_timeout: int = 60) -> AcpAgent:
    async def on_update(evt):
        return None

    async def on_permission(evt):
        return {"outcome": {"outcome": "cancelled"}}

    cfg = AgentConfig(id="pi", name="Pi", cmd=["x"], cwd=".",
                      idle_timeout=idle_timeout)
    return AcpAgent(cfg, on_update, on_permission)


def _newfut():
    return asyncio.get_running_loop().create_future()


# ---------------------------------------------------------------- 静默判定

def test_一直静默就掐不用等满绝对上限():
    """绝对上限 2s、静默上限 0.2s → 0.2s 就该掐。
    等满 2s 才发信号是这条改动要修的原病：一个字不吐的挂死轮次也要等到 cap。"""
    async def run():
        a = _agent()
        fut = _newfut()
        t0 = time.monotonic()
        with pytest.raises(AcpStalled) as got:
            await a._await_idle(fut, timeout=2.0, idle=0.2)
        spent = time.monotonic() - t0
        assert 0.15 <= spent < 1.2, f"掐得太早或太晚（{spent:.2f}s）：窗口没按 idle 走"
        assert got.value.agent_id == "pi"
        assert "静默" in str(got.value)
        assert got.value.silent >= 0
        fut.cancel()
    asyncio.run(run())


def test_有活动就往后推最后只撞绝对上限():
    """每 0.05s 报一次动静，静默上限 0.2s 永远不该触发；
    绝对上限 0.4s 到点 → 抛 TimeoutError（走房间里的 turn_timeout 分支）。"""
    async def run():
        a = _agent()
        fut = _newfut()

        async def heartbeat():
            while True:
                await asyncio.sleep(0.05)
                a.mark_progress()

        hb = asyncio.create_task(heartbeat())
        try:
            with pytest.raises(asyncio.TimeoutError):
                await a._await_idle(fut, timeout=0.4, idle=0.2)
        finally:
            hb.cancel()
            fut.cancel()
    asyncio.run(run())


def test_中途断流在静默到点时被掐():
    """吐了几下然后停：心跳停掉之后，间隔从最后一次活动重新算，
    而不是从这一轮开头算——否则慢启动的 agent 会被误杀。"""
    async def run():
        a = _agent()
        fut = _newfut()

        async def burst_then_stop():
            for _ in range(3):
                await asyncio.sleep(0.05)
                a.mark_progress()

        b = asyncio.create_task(burst_then_stop())
        t0 = time.monotonic()
        try:
            with pytest.raises(AcpStalled):
                await a._await_idle(fut, timeout=5.0, idle=0.25)
        finally:
            await b
            fut.cancel()
        assert time.monotonic() - t0 < 2.0
    asyncio.run(run())


# ---------------------------------------------------------------- 正常返回

def test_返回结果时切片等待不取消在飞的请求():
    """`asyncio.wait_for(fut)` 超时会把 fut 一起取消——那样每过一次静默切片，
    真实请求就被作废一次，最后一定以「进程错误」收场。shield 是必须的。

    这里让 agent 每 0.05s 动一下、0.3s 出结果，而 idle=0.2：
    中间必然跨过至少一次切片超时，但请求不能被切片取消。
    """
    async def run():
        a = _agent()
        fut = _newfut()

        async def answer():
            for _ in range(6):
                await asyncio.sleep(0.05)
                a.mark_progress()
            fut.set_result({"stopReason": "end_turn"})

        t = asyncio.create_task(answer())
        got = await a._await_idle(fut, timeout=2.0, idle=0.2)
        assert got == {"stopReason": "end_turn"}
        assert fut.cancelled() is False
        await t
    asyncio.run(run())


def test_绝对上限已经到点就立刻返回():
    """deadline 过期时不能再进 wait_for：那会拿一个 0/负数的 timeout，
    asyncio 直接 ValueError，房间里看到的就不是超时而是崩。"""
    async def run():
        a = _agent()
        fut = _newfut()
        with pytest.raises(asyncio.TimeoutError):
            await a._await_idle(fut, timeout=0.0, idle=0.2)
        fut.cancel()
    asyncio.run(run())


def test_静默上限不小于绝对上限时走老路径():
    """`request(idle=0)`（没配）必须和改动前完全一致：一次 wait_for，
    抛的是 TimeoutError，不是 AcpStalled。"""
    async def run():
        a = _agent(idle_timeout=0)
        called = []

        async def fake_write(obj):
            called.append(obj)

        a._write = fake_write
        fut = _newfut()
        rid = a._nid + 1

        async def answer():
            await asyncio.sleep(0.02)
            a._pending[rid].set_result({"ok": True})

        t = asyncio.create_task(answer())
        got = await a.request("session/prompt", {}, timeout=1.0,
                              idle=a.cfg.idle_timeout)
        assert got == {"ok": True}
        assert len(called) == 1
        await t
    asyncio.run(run())


def test_配了静默上限才走两条都等():
    async def run():
        a = _agent(idle_timeout=5)

        async def fake_write(obj):
            return None

        a._write = fake_write
        seen = {}

        async def spy(fut, timeout, idle):
            seen["idle"] = idle
            fut.set_result({"stopReason": "end_turn"})
            return {"stopReason": "end_turn"}

        a._await_idle = spy
        got = await a.request("session/prompt", {}, timeout=30,
                              idle=a.cfg.idle_timeout)
        assert got["stopReason"] == "end_turn"
        assert seen["idle"] == 5
    asyncio.run(run())


def test_静默上限不比绝对上限短时不启用():
    """idle ≥ timeout 时活动基永远不会先触发，走一次普通 wait_for 就够——
    多一层切片只会把绝对上限的 TimeoutError 变成难读的静默文案。"""
    async def run():
        a = _agent(idle_timeout=60)

        async def fake_write(obj):
            return None

        a._write = fake_write
        fut_holder = []

        async def spy(fut, timeout, idle):
            fut_holder.append((timeout, idle))
            return {"stopReason": "end_turn"}

        a._await_idle = spy

        async def answer():
            await asyncio.sleep(0.02)
            a._pending[a._nid].set_result({"stopReason": "end_turn"})

        t = asyncio.create_task(answer())
        await a.request("session/prompt", {}, timeout=30, idle=60)
        assert fut_holder == []            # 没走切片那条路
        await t
    asyncio.run(run())


# ---------------------------------------------------------------- 进程侧

def test_更新会重置静默窗口():
    """`session/update` 是唯一的重置点；漏接一个就等于把在跑的轮次判死。"""
    async def run():
        a = _agent()
        a.last_progress = 0.0
        await a._dispatch({"method": "session/update",
                           "params": {"sessionId": "S", "update": {}}})
        assert a.last_progress > 0
    asyncio.run(run())


def test_等批准也算活动():
    """反向请求（申请权限）说明它活着、只是被人类挡住。
    不算活动的话，等人批准超过 idle 的轮次会被误判成卡死。"""
    async def run():
        a = _agent()

        async def fake_write(obj):
            return None

        a._write = fake_write
        a.last_progress = 0.0
        await a._dispatch({"id": 9, "method": "session/request_permission",
                           "params": {}})
        await asyncio.sleep(0.05)
        assert a.last_progress > 0
    asyncio.run(run())


def test_本轮开头会重置窗口():
    """上一轮残留的时间戳会让这一轮一进来就「已经静默了很久」，
    表现为随机掐死，查不到原因。"""
    async def run():
        a = _agent()
        a.alive = True
        a.session_id = "S-1"
        a.last_progress = 0.0
        before = time.monotonic()

        async def fake_request(method, params, timeout=600, idle=0):
            return {"stopReason": "end_turn"}

        a.request = fake_request
        await a.prompt("说一句", timeout=30)
        assert a.last_progress >= before
    asyncio.run(run())
