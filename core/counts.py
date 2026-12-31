"""一场发言的**次数**预算：请求 / 唤醒 / 执行。

时间线管的是「跑了多久」，一共三条：`run_budget_seconds`（整场）、
`turn_timeout`（单轮）、`idle_timeout`（静默看门狗）。它们管不住「跑了多少次」，
因为这两种病的症状正交——实测过的那种：

    一句「开报个数」叫醒 4 个 agent，串了 12 步，每步 3 秒。
    墙钟 36 秒、单轮没超时、也没静默，三条时间线全都不响；
    但那已经是 12 次模型请求 + 几十次工具执行，token 全花在「次数」上。

三条计数各自防的东西：

  requests    整场模型请求总数。超了就收尾，和「到点了」一样把「谁还没轮到」报出来。
  wakes       单个 agent 被**同类点名叫醒**的次数。这条防的是 A@B、B@A 互相甩：
              `attempts`（core/turntaking）记的是「被叫到几次」，含补位；
              wake 只记「上一条 agent 的话点名了它」，所以它恰好就是那条会自己转起来的边。
              人点名**不烧**这个预算——那是人的决定，预算不该拦人的嘴。
  executions  整场工具执行数。agent 跑工具时不回文本、多数也不发权限请求，
              只有 `session/update` 里的 `tool_call` 能看见，所以只能在那里数。

上限填 0 = 不设（和 `run_budget_seconds` 同一个约定）。
三条都是「到上限就停，并且说清为什么停」，不静默丢弃：计数出错最难查的症状
是「它自己停了但没人知道为什么」，所以每条都写审计 + 播一条说明上限的 notice。
"""

from __future__ import annotations

from dataclasses import dataclass, field

# 默认值取宽：正常聊天碰不到，碰到的时候一定是在绕圈。
# 换算依据（实测）：4 人 rounds=1 的一场是 4~8 次请求；
# 一次「让它查代码」的发言，一个 agent 就能跑 5~10 个工具。
DEFAULT_REQUESTS = 30
DEFAULT_WAKES = 3
DEFAULT_EXECUTIONS = 40


def _pick(cfg: dict, key: str, default: int) -> int:
    """显式写 0 = 不设；没写 / 写成空串 = 用默认值。

    这里不能写 `int(cfg.get(key) or default)`：那样 0 会被吃成 default，
    「我不想限请求数」就再也表达不出来——和 `run_budget_seconds` 是同一个坑。
    """
    v = cfg.get(key)
    if v is None or v == "":
        return int(default)
    return max(0, int(v))


@dataclass
class RunCounts:
    max_requests: int = DEFAULT_REQUESTS
    max_wakes: int = DEFAULT_WAKES
    max_executions: int = DEFAULT_EXECUTIONS

    requests: int = 0
    executions: int = 0
    wakes: dict[str, int] = field(default_factory=dict)

    # ---------- 记账 ----------

    def request(self) -> int:
        """一次模型请求已经打出去了。返回累计值（0 上限时界面也要能显示次数）。"""
        self.requests += 1
        return self.requests

    def execution(self) -> int:
        self.executions += 1
        return self.executions

    def wake(self, agent_id: str) -> int:
        """一次「被同类的点名叫醒」。返回该 agent 的累计值。"""
        self.wakes[agent_id] = self.wakes.get(agent_id, 0) + 1
        return self.wakes[agent_id]

    def reset(self) -> None:
        """开一场新的：清计数，留上限。

        上限在 `from_config` 里读一次就够了，但计数**必须**按场清——
        跟着进程走的话，聊到下午房间会因为「上午那一场」拒绝发言。
        """
        self.requests = 0
        self.executions = 0
        self.wakes = {}

    # ---------- 判定（0 = 不设，永远 False） ----------

    def out_of_requests(self) -> bool:
        return self.max_requests > 0 and self.requests >= self.max_requests

    def out_of_wakes(self, agent_id: str) -> bool:
        return self.max_wakes > 0 and self.wakes.get(agent_id, 0) >= self.max_wakes

    def out_of_executions(self) -> bool:
        return self.max_executions > 0 and self.executions >= self.max_executions

    def as_dict(self) -> dict:
        """给审计 title 用的紧凑快照。键名用中文，和审计里其它字段一个风格。"""
        return {"请求": self.requests, "唤醒": dict(self.wakes), "执行": self.executions}


def from_config(conv: dict | None) -> RunCounts:
    """读 `conversation` 里的三条计数上限。"""
    conv = conv or {}
    return RunCounts(
        max_requests=_pick(conv, "max_requests", DEFAULT_REQUESTS),
        max_wakes=_pick(conv, "max_wakes_per_agent", DEFAULT_WAKES),
        max_executions=_pick(conv, "max_executions", DEFAULT_EXECUTIONS),
    )
