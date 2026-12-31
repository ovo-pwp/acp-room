"""次数预算（core/counts.py）—— 请求 / 叫醒 / 执行三条计数线。

单独一个文件的原因和另外三条时间线一样：**计数出错不报错**。
症状是「一句话串了 30 次请求，谁都不知道为什么停」或者
「预算把正常聊天掐了，而审计里写着到点了」。

这里只测纯函数：三条计数各自的上限语义、以及 `0 = 不设` 这个约定
（它和 `run_budget_seconds` 是同一个坑）。
接线（到顶之后真的停下来）在 tests/test_room_pacing.py。
"""

from core.counts import (DEFAULT_EXECUTIONS, DEFAULT_REQUESTS, DEFAULT_WAKES,
                         RunCounts, from_config)


# ---------- 读配置 ----------

def test_没写就用默认值():
    c = from_config({})
    assert (c.max_requests, c.max_wakes, c.max_executions) == (
        DEFAULT_REQUESTS, DEFAULT_WAKES, DEFAULT_EXECUTIONS)


def test_显式写0是不设而不是回到默认():
    """这是本模块最容易写错的一行。

    `int(cfg.get(key) or default)` 会把 0 吃成 default，
    于是「我不想限请求数」这句话再也表达不出来——
    `run_budget_seconds` 早期就踩过，同一个坑不能踩第二次。
    """
    c = from_config({"max_requests": 0, "max_wakes_per_agent": 0, "max_executions": 0})
    assert (c.max_requests, c.max_wakes, c.max_executions) == (0, 0, 0)
    assert c.out_of_requests() is False
    assert c.out_of_wakes("pi") is False
    assert c.out_of_executions() is False


def test_不设时跑一百次也不算超():
    c = RunCounts(max_requests=0, max_wakes=0, max_executions=0)
    for _ in range(100):
        c.request()
        c.execution()
        c.wake("pi")
    assert c.requests == 100 and c.executions == 100
    assert c.out_of_requests() is False
    assert c.out_of_executions() is False
    assert c.out_of_wakes("pi") is False


def test_整个conversation缺失也不炸():
    """config.json 里没写 conversation 时是 None，不是 {}。"""
    assert from_config(None).max_requests == DEFAULT_REQUESTS


def test_负数按不设处理():
    """上限写负数等于"永远超限"，那会把房间锁死；钳到 0（= 不设）。"""
    c = from_config({"max_requests": -5})
    assert c.max_requests == 0
    c.request()
    assert c.out_of_requests() is False


# ---------- 判定语义 ----------

def test_到顶那次算超并且之后一直超():
    c = RunCounts(max_requests=2, max_wakes=0, max_executions=0)
    assert c.out_of_requests() is False
    c.request()
    assert c.out_of_requests() is False
    c.request()
    assert c.out_of_requests() is True
    c.request()
    assert c.out_of_requests() is True


def test_跨过上限的那一次可以用等号识别():
    """room.py 靠 `execution() == max_executions` 做到顶播报只做一次。

    这个写法看着像巧合，其实是刻意选的：它不需要额外存一个"已经报过"的标志位，
    而标志位一旦忘了随场清零，症状就是「下午的房间每条工具都播一次」。
    """
    c = RunCounts(max_executions=3, max_requests=0, max_wakes=0)
    hits = [c.execution() == c.max_executions for _ in range(5)]
    assert hits == [False, False, True, False, False]

    w = RunCounts(max_wakes=2, max_requests=0, max_executions=0)
    assert [w.wake("pi") == w.max_wakes for _ in range(3)] == [False, True, False]


def test_叫醒按人分别记():
    c = RunCounts(max_wakes=2, max_requests=0, max_executions=0)
    c.wake("pi")
    c.wake("pi")
    assert c.out_of_wakes("pi") is True
    assert c.out_of_wakes("omp") is False
    assert c.wakes == {"pi": 2}


def test_请求和执行是两条独立的线():
    """请求数到顶不该让执行数看起来也到顶——排查时要知道掐的是哪条。"""
    c = RunCounts(max_requests=1, max_wakes=0, max_executions=50)
    c.request()
    assert c.out_of_requests() is True
    assert c.out_of_executions() is False


# ---------- 按场清零 ----------

def test_reset清计数但留上限():
    c = from_config({"max_requests": 5, "max_wakes_per_agent": 2, "max_executions": 9})
    c.request()
    c.execution()
    c.wake("pi")
    c.reset()
    assert (c.requests, c.executions, c.wakes) == (0, 0, {})
    # 上限还在：下一场仍然按同一套规则收
    assert (c.max_requests, c.max_wakes, c.max_executions) == (5, 2, 9)


def test_计数快照给审计用():
    c = RunCounts(max_requests=3, max_wakes=2, max_executions=4)
    c.request()
    c.wake("pi")
    c.execution()
    assert c.as_dict() == {"请求": 1, "唤醒": {"pi": 1}, "执行": 1}
