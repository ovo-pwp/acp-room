"""引擎接入层的单测 —— 全部纯数据，不起任何 ACP 进程。

这里锁的都是**已经咬过人的形状**，不是臆想的边界：

- 能力标记是空对象 `{}`，`bool({})` 为 False（实测踩过，症状是"永远走新开 session"）；
- 坏引擎每轮被重新 spawn（`npx` 冷启动几十秒，一场里一个坏的就拖住全场）。
"""

import time

from core.engines import (BACKOFF_SECONDS, READY, UNAVAILABLE, UNKNOWN,
                          Engine, accepts_images, caps_from)


def _info(**caps) -> dict:
    return {"agentInfo": {"name": "pi-acp", "version": "0.0.34"},
            "agentCapabilities": caps}


# ---------- 能力探测 ----------

def test_空对象的能力标记也算支持():
    """resume 的值是 `{}` 而不是 true。判真值会永远判成不支持。"""
    caps = caps_from(_info(sessionCapabilities={"resume": {}}))
    assert caps["resume"] is True


def test_loadsession_要真值():
    assert caps_from(_info(loadSession=True))["load"] is True
    assert caps_from(_info(loadSession=False))["load"] is False
    assert caps_from(_info())["load"] is False


def test_图片能力从_promptCapabilities_里读():
    caps = caps_from(_info(promptCapabilities={"image": True, "audio": False,
                                              "embeddedContext": True}))
    assert caps["image"] is True
    assert caps["audio"] is False
    assert caps["embedded_context"] is True


def test_缺字段一律当不支持():
    """认不出来的一律 False：把不支持当支持，症状是内容被静默丢掉。"""
    assert caps_from(None)["image"] is False
    assert caps_from({})["resume"] is False
    assert caps_from({"agentCapabilities": None})["load"] is False


def test_记下适配器身份():
    e = Engine("pi").became_ready(_info())
    assert e.name == "pi-acp"
    assert e.version == "0.0.34"


# ---------- 冷却阶梯 ----------

def test_冷却按连续失败次数递增():
    e = Engine("codex")
    waits = []
    now = 1000.0
    for _ in range(len(BACKOFF_SECONDS) + 2):
        e.became_unavailable("启动失败", now)
        waits.append(e.retry_at - now)
    assert waits == [0, 30, 120, 600, 600, 600]


def test_第一次失败不罚():
    """可能只是网断了一下 —— 立刻允许再试，别把瞬时故障当坏引擎。"""
    e = Engine("codex").became_unavailable("boom", 500.0)
    assert e.fails == 1
    assert e.may_try(500.0) is True


def test_冷却没到不能再试():
    e = Engine("codex")
    e.became_unavailable("boom", 500.0)      # 第 1 次：罚 0
    e.became_unavailable("boom", 501.0)      # 第 2 次：罚 30
    assert e.may_try(520.0) is False
    assert e.wait_left(520.0) == 11
    assert e.may_try(531.0) is True
    assert e.wait_left(531.0) == 0


def test_成功会把失败次数清零():
    e = Engine("codex")
    for _ in range(3):
        e.became_unavailable("boom", 0.0)
    assert e.fails == 3
    e.became_ready(_info())
    assert (e.state, e.fails, e.retry_at) == (READY, 0, 0.0)
    # 再来一次失败，回到第一档而不是接着上次的档位罚
    e.became_unavailable("boom", 900.0)
    assert e.fails == 1 and e.cooldown() == 0


def test_恢复后仍然留着最后一次错误():
    """间歇性掉线只有这一条线索，清了就没法查。"""
    e = Engine("codex").became_unavailable("no rollout found", 0.0)
    e.became_ready(_info())
    assert e.last_error == "no rollout found"


def test_没试过的引擎可以试():
    e = Engine("omp")
    assert e.state == UNKNOWN
    assert e.may_try(time.monotonic()) is True
    assert e.usable() is False


def test_错误文本截断():
    e = Engine("x").became_unavailable("长" * 500, 0.0)
    assert len(e.last_error) == 200


# ---------- 能力怎么被用 ----------

def test_没探测过不要悄悄丢图片():
    assert accepts_images(None) is True
    assert accepts_images(Engine("pi")) is True
    assert accepts_images(Engine("pi").became_ready(_info(promptCapabilities={"image": False}))) is False
    assert accepts_images(Engine("pi").became_ready(_info(promptCapabilities={"image": True}))) is True


def test_as_dict_不带内部键():
    e = Engine("pi").became_ready(_info(promptCapabilities={"image": True}))
    d = e.as_dict()
    assert d["caps"] == {"load": False, "image": True, "audio": False,
                        "embedded_context": False, "resume": False,
                        "list": False, "delete": False}
    assert all(not k.startswith("_") for k in d["caps"])
