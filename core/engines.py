"""引擎接入：一台 agent 的「能不能用」与「能用到哪」。

## 为什么要有这个模块

房间以前只知道两件事：配置里有没有它（`specs`）、进程起没起（`agents`）。
但「起了进程」和「这轮能派活」不是一回事，中间那段是全凭感觉处理的：

- 启动失败的 agent 还留在名册里，每轮都被选中、每轮都失败一次。
  `AcpAgent.prompt()` 里有一句「进程不在就自动重启」，于是**每一轮都会重新 spawn 一次**——
  `npx` 冷启动是几十秒，一场四个人里坏一个就是整场卡在那个人身上。
- 适配器声明的能力（能不能收图、能不能接回上次会话）只在 `core/agent.py`
  建会话那一次读过，房间这边完全不知道，所以附件是无条件发的。

这两件事的共性是：**都是「一台引擎坏了」的处理**，和「这个房间怎么编排」无关。
所以放进 core，纯数据、纯函数，能脱离 room 单测。

## 时间从外面传

`now` 一律是参数（`time.monotonic()` 的值），模块内部不调时钟。
冷却这种逻辑一旦自己取时间就没法测「第 3 次失败后到底等多久」，
只能 sleep 真时间——那是测试里最坏的一种债。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

# 连续失败后的冷却（秒）。第一档 0 = 第一次失败不罚，立刻可以再试（可能只是网断了一下）。
# 之后 30s / 2min / 10min，超出用最后一档封顶：坏掉的引擎不会被永久判死，
# 但也不会每轮都重新 spawn 一次把整场拖住。
BACKOFF_SECONDS: tuple[int, ...] = (0, 30, 120, 600)

# 界面与审计里用的状态词。集中一处，免得各处各写各的同义词。
UNKNOWN = "unknown"          # 还没试过
READY = "ready"              # 连接正常，可以派活
UNAVAILABLE = "unavailable"  # 试过且坏了，在冷却里


def caps_from(info: dict[str, Any] | None) -> dict[str, bool]:
    """把 `initialize` 的返回摊平成一串布尔。

    ACP 这边有个已经咬过人的形状：**能力标记可以是空对象 `{}`**，
    `sessionCapabilities.resume` 就是。`bool({})` 是 False，于是"明明支持却永远
    走新开"。所以这里凡是"键在即支持"的标记一律用 `in`，不判真值。
    （`loadSession` 是唯一一个真值标记，它必须是 `true` 才算支持。）

    认不出来的一律当 False——把不支持的当成支持，症状是发出去的东西被静默丢掉。
    """
    caps = (info or {}).get("agentCapabilities") or {}
    prompt_caps = caps.get("promptCapabilities") or {}
    session_caps = caps.get("sessionCapabilities") or {}
    out: dict[str, bool] = {}

    # 真值类：必须是 true
    out["load"] = bool(caps.get("loadSession"))
    for key in ("image", "audio", "embeddedContext"):
        out[_snake(key)] = bool(prompt_caps.get(key))

    # 「键在即支持」类：值是 {} 也算
    for key in ("resume", "list", "delete"):
        out[_snake(key)] = key in session_caps
    return out


def _snake(camel: str) -> str:
    """embeddedContext -> embedded_context。只有这几项，不必写通用转换器。"""
    return camel.replace("Context", "_context").replace("Session", "_session").lower()


@dataclass
class Engine:
    """一台引擎的运行时健康度。状态机很简单：

        unknown --成功--> ready
        unknown --失败--> unavailable --冷却到点后又试着起--> ready / 继续 unavailable

    `unavailable` 不等于"从房间移除"。配置里它还在、历史发言还在、
    人照样能点名它——只是编排**不再自动**把活派给它。
    """

    agent_id: str
    state: str = UNKNOWN
    reason: str = ""
    fails: int = 0
    last_error: str = ""
    retry_at: float = 0.0
    caps: dict[str, bool] = field(default_factory=dict)
    name: str = ""
    version: str = ""

    # ---------- 状态迁移 ----------

    def became_ready(self, info: dict[str, Any] | None = None,
                     reason: str = "") -> "Engine":
        self.state = READY
        self.fails = 0
        self.retry_at = 0.0
        self.reason = reason
        # last_error 故意不清：恢复之后界面上还能看到"它刚才坏过一次，原因是 X"，
        # 那是排查间歇性掉线唯一留下的线索。
        if info is not None:
            self.caps = caps_from(info)
            agent_info = (info or {}).get("agentInfo") or {}
            self.name = str(agent_info.get("name") or agent_info.get("title") or "")
            self.version = str(agent_info.get("version") or "")
        return self

    def became_unavailable(self, error: str, now: float) -> "Engine":
        """一次失败。罚多久由 `fails`（连续失败次数）决定，不是由 error 内容决定。

        这里刻意不看错误文本：`npx` 拉包超时和「命令不存在」要隔 30s 还是隔很久，
        猜错的代价是坏引擎每轮被重试一次。宁可一律按次数罚。
        """
        self.state = UNAVAILABLE
        self.fails += 1
        self.last_error = str(error)[:200]
        self.retry_at = now + self.cooldown()
        return self

    def cooldown(self) -> int:
        """本次失败之后该等多久（秒）。`fails` 已经加过 1，所以减 1 取档。"""
        idx = min(max(self.fails - 1, 0), len(BACKOFF_SECONDS) - 1)
        return BACKOFF_SECONDS[idx]

    # ---------- 编排要问的两件事 ----------

    def usable(self) -> bool:
        return self.state == READY

    def may_try(self, now: float) -> bool:
        """现在能不能再试一次起进程。

        ready 当然能；unknown（还没试过）能；unavailable 只有在冷却到点后才能——
        这条就是"坏引擎不再每轮被 spawn"的那个闸。
        """
        if self.state != UNAVAILABLE:
            return True
        return now >= self.retry_at

    def wait_left(self, now: float) -> int:
        if self.state != UNAVAILABLE:
            return 0
        return max(0, int(self.retry_at - now))

    # ---------- 给界面/审计 ----------

    def as_dict(self) -> dict[str, Any]:
        return {
            "id": self.agent_id,
            "state": self.state,
            "reason": self.reason,
            "fails": self.fails,
            "last_error": self.last_error,
            "adapter": self.name,
            "adapter_version": self.version,
            "caps": {k: v for k, v in self.caps.items() if not k.startswith("_")},
        }


def accepts_images(engine: Engine | None) -> bool:
    """这台引擎能不能收图片附件。

    没探测过（`caps` 是空的）时**返回 True**：宁可照老行为发出去，
    不要因为"我们还没问过它"就悄悄丢图片——丢内容比丢一次报错难查得多。
    """
    if engine is None or not engine.caps:
        return True
    return bool(engine.caps.get("image"))
