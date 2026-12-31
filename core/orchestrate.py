"""编排准入 —— 「下一步能不能开口」只有一个地方回答。

## 为什么要抽这一层

在抽之前，同一个问题在四处各问一遍，每处规则还不太一样：

    _free_session  → if not self.running / run_budget / out_of_requests
    轮询模式的循环  → 同上三条，但少了 running 那条
    _execute       → 引擎在不在冷却里
    turntaking     → 这家说满几次了

四条线各自都对，坏在没有一个人能说出**整场一共几种拒绝**。真实代价长这样：
新加一条线时只补了一处，另一种模式就漏了（`running` 那条就这么漏过一次），
症状是"停了但还在跑"。所以规则搬进纯函数，`room.py` 只负责把判决变成审计和文案。

## 三件事分开

- `admit_step`：**这一场**还能不能再开一步（时间线 + 次数线 + 有没有被停掉）。
- `admit_turn`：**这一台**现在能不能派活（引擎冷却 + 同一家不重叠 + 尝试次数）。
- `reconcile` / `invariants`：**事后**对着事件流检查——上一场是正常收的还是被打断的，
  以及有没有出现"逻辑上不该存在"的事件。
- `from_first_start`：检查前先切掉"编排还没上线"那一段历史，否则每条自检都会被
  旧数据里必然存在的缺口永久触发。

前两个决定行为，后两个只是读历史，绝不反过来改状态。
编排里最难的从来不是决定，是决定完之后还能不能解释自己为什么那么决定。

## 为什么事件流要记 run_start / run_end

落盘只有发言（`turns.jsonl`）和一堆分散的审计行，**一场的边界从来没被记过**。
于是进程被中断之后，房间里没有任何东西能说明"上一场跑到哪一步就没了"，
界面上只能凭 `running` 猜——而 `running` 是内存里的，崩了就归零，
表现是"明明卡在发言中，重启又一切正常"。两条事件就把这场夹住了，
`reconcile()` 拿到的是一场的起止而不是猜测。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

# 一场的边界事件。审计里以前只有"某件事发生了"，没有"一件事开始了 / 结束了"。
RUN_START = "run_start"
RUN_END = "run_end"


@dataclass(frozen=True)
class Admit:
    """一条准入判决。

    `allow=False` 时必须带齐 `event/tool/title/detail`——那四样就是审计行的骨架。
    判决和文案分不开，是因为出现过"代码里拒了，日志只有一句 fail"的情况，
    事后完全不知道该放宽哪条线。
    """

    allow: bool
    rule: str = ""
    event: str = ""
    tool: str = ""
    title: str = ""
    detail: str = ""

    @staticmethod
    def yes(rule: str = "") -> "Admit":
        return Admit(True, rule=rule)

    def as_audit_kwargs(self, agent: str = "", turn_seq: int = 0) -> dict[str, Any]:
        return {
            "agent": agent, "turn_seq": turn_seq, "event": self.event,
            "tool": self.tool, "title": self.title,
            "status": "cancelled" if self.rule == "stopped" else "error",
            "decision": "deny", "rule": self.detail,
        }


@dataclass
class StepGate:
    """一场还能不能再开下一步。字段全是**事实**，不含策略。"""

    running: bool = True
    has_speaker: bool = True
    elapsed: float = 0.0            # 这一场已经跑了多少秒
    budget_seconds: int = 0         # 0 = 不设
    requests: int = 0
    max_requests: int = 0           # 0 = 不设


def admit_step(g: StepGate) -> Admit:
    """顺序是固定的，而且必须固定。

    先判 `running` 再判预算：人按了停止，界面应该说"停了"，
    不该报一条"到点了"——那会让人以为预算设得太紧，去放宽一条根本没触发的线。
    """
    if not g.running:
        return Admit(False, rule="stopped", event="run_stopped", tool="orchestration",
                     title="人为停止", detail="这一场已被停止，不再开下一步")
    if not g.has_speaker:
        return Admit(False, rule="no_speaker", event="run_no_speaker",
                     tool="orchestration", title="无人可派",
                     detail="没有任何人可派活：名册空了，或在场的全被摘出去了")
    if g.budget_seconds and g.elapsed > g.budget_seconds:
        return Admit(False, rule="run_budget", event="run_budget", tool="budget",
                     title=f"{int(g.elapsed)}s",
                     detail=f"墙钟 {int(g.elapsed)}s > 上限 {g.budget_seconds}s"
                            f"（conversation.run_budget_seconds）")
    if g.max_requests and g.requests >= g.max_requests:
        return Admit(False, rule="run_requests", event="run_requests", tool="budget",
                     title=f"{g.requests}次",
                     detail=f"整场请求 {g.requests} 次 ≥ 上限 {g.max_requests} 次"
                            f"（conversation.max_requests）")
    return Admit.yes()


@dataclass
class TurnGate:
    """这一台引擎现在能不能派活。"""

    engine_state: str = "ready"     # unknown | ready | unavailable
    cooldown_left: int = 0          # 冷却还剩几秒；0 = 现在就能试
    busy: bool = False              # 它已经有一轮在跑
    attempts: int = 0
    max_attempts: int = 0           # 0 = 不设（由步数预算兜底）


def admit_turn(g: TurnGate) -> Admit:
    """判 `cooldown_left` 而不是判 `state == unavailable`。

    连续坏了两次的引擎才进冷却；第一次失败罚 0 秒，等于"下一轮照常试"。
    只看状态会把偶发故障判成永久坏掉。
    """
    if g.busy:
        return Admit(False, rule="overlap", event="turn_overlap", tool="orchestration",
                     title="它还在说",
                     detail="同一台引擎不能同时跑两轮：上一轮还没结束（不重入）")
    if g.engine_state == "unavailable" and g.cooldown_left > 0:
        return Admit(False, rule="engine", event="engine_skip", tool="engine",
                     title=f"{g.cooldown_left}s 后重试",
                     detail=f"这台引擎连不上，{g.cooldown_left}s 后才再试（本轮不重新起进程）")
    if g.max_attempts and g.attempts >= g.max_attempts:
        return Admit(False, rule="attempts", event="turn_attempt_cap", tool="turntaking",
                    title=f"{g.attempts}/{g.max_attempts}",
                    detail=f"它已被叫过 {g.attempts} 次（上限 {g.max_attempts}），不再派给它")
    return Admit.yes()


# ---------------------------------------------------------------- 一场的起止


def start_row(*, mode: str, initiator: str, roster: int,
              budget_seconds: int, max_requests: int) -> dict[str, Any]:
    """`audit.write(**start_row(...))` 的参数。"""
    caps = []
    if budget_seconds:
        caps.append(f"墙钟 {budget_seconds}s")
    if max_requests:
        caps.append(f"请求 {max_requests}次")
    return {
        "agent": "orchestrator", "turn_seq": 0, "event": RUN_START,
        "tool": "orchestration", "title": mode, "status": "ok", "decision": "allow",
        "rule": f"{mode}模式，{roster} 人在场，" + ("；".join(caps) if caps else "没设预算"),
        "initiator": initiator,
    }


def end_row(*, mode: str, steps: int, requests: int, elapsed: float,
            why: str = "", initiator: str = "person") -> dict[str, Any]:
    """收场那一行。`why` 是"为什么收"，正常跑完是空串。

    有 `why` 的那几条是排查时最先看的：一场只跑了 3 步就结束，
    原因写不出来的话，下次还得从头复现。
    """
    return {
        "agent": "orchestrator", "turn_seq": 0, "event": RUN_END,
        "tool": "orchestration", "title": f"{steps}步/{requests}次请求",
        "status": "ok", "decision": "allow",
        "rule": (f"{why}｜" if why else "") +
                f"本场结束：{mode}模式，{steps} 步，{int(elapsed)}s",
        "initiator": initiator, "ms": int(elapsed * 1000),
    }


# ---------------------------------------------------------------- 对账与自检


@dataclass
class OpenRun:
    """一场开了但没记结束——进程被打断留下的形状。"""

    started_at: str
    mode: str
    initiator: str = ""
    steps: int = 0
    requests: int = 0
    last_event: str = ""
    last_agent: str = ""
    turn_seq: int = 0

    def as_dict(self) -> dict[str, Any]:
        return {"started_at": self.started_at, "mode": self.mode,
                "initiator": self.initiator, "steps": self.steps,
                "requests": self.requests, "last_event": self.last_event,
                "last_agent": self.last_agent, "turn_seq": self.turn_seq}


def reconcile(rows: list[dict[str, Any]]) -> list[OpenRun]:
    """把事件流扫一遍，找出没被 `run_end` 夹住的 `run_start`。

    只读，不改任何东西。正常收场 = 一条 run_start 配一条 run_end；
    剩下的那些就是"上一场死在哪一步"的直接答案（`last_event` / `last_agent`）。
    """
    open_runs: list[OpenRun] = []
    for r in rows:
        ev = r.get("event")
        if ev == RUN_START:
            open_runs.append(OpenRun(started_at=str(r.get("ts") or r.get("at") or ""),
                                      mode=str(r.get("title") or ""),
                                      initiator=str(r.get("initiator") or "person")))
            continue
        if not open_runs:
            continue
        cur = open_runs[-1]
        if ev == RUN_END:
            open_runs.pop()
            continue
        if ev == "turn_pick":
            cur.steps += 1
        if ev in ("turn_ok", "turn_wait", "turn_empty", "turn_blocked"):
            cur.requests += 1
        cur.last_event = str(ev or "")
        cur.last_agent = str(r.get("agent") or "")
        cur.turn_seq = int(r.get("turn_seq") or 0)
    return open_runs


# 一条拒绝事件对应哪个上限。写 0 = 不设，就该永远不会出现这条事件。
_DENY_FOR_CAP = {
    "run_budget": "conversation.run_budget_seconds",
    "run_requests": "conversation.max_requests",
    "run_executions": "conversation.max_executions",
    "turn_wake_cap": "conversation.max_wakes_per_agent",
    "turn_attempt_cap": "conversation.max_per_agent",
}


def from_first_start(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """切到第一条 `run_start` 为止，之前的行全部丢掉。

    为什么不直接对整份审计跑 `invariants`：那之前的历史属于"编排还没上线"的年代，
    里面有 turn_pick 却没有 run_start，于是每次都报一条
    "N 条 turn_pick 出现在任何 run_start 之前"。这条告警**永远消不掉**
    （旧数据不会自己长出起止行），结果是把真信号埋在一个必然存在的噪音里。
    同理，读一个尾窗口时头部可能正好切在一场中间，也必须先丢掉半截。

    整个窗口里一条 run_start 都没有 → 返回空列表，什么都不检查。
    这不是漏检：没有起止记录就说明这一段时间里压根没跑过（或全是旧年代），
    没有可对账的东西。
    """
    i = next((i for i, r in enumerate(rows) if r.get("event") == RUN_START), None)
    return rows[i:] if i is not None else []


def open_tail(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """最后一条 `run_end` **之后**的那些行。

    对账问的是"现在有没有一场还开着"，不是"历史上有没有崩过"。最后一次正常收场
    之前的 run_start 全都结案了——包括崩溃留下的残骸：它后来若有任何一场正常收场，
    就说明房间活得好好的。不先切这一刀，`reconcile` 会把每一次崩溃的疤永久数进
    "开了没结束"，而那条告警消不掉，因为它对着的是再也不会变的历史。
    """
    i = max((idx for idx, r in enumerate(rows)
             if r.get("event") == RUN_END), default=-1)
    return rows[i + 1:]


def max_concurrent(rows: list[dict[str, Any]]) -> int:
    """扫一遍的同时最多有几场开着。

    这和"最后剩一场没合上"是两种病：重叠是锁被绕过（两场真在同时跑），
    剩一场是进程被打断。只有重叠是绝对不该发生的。
    """
    cur = peak = 0
    for r in rows:
        ev = r.get("event")
        if ev == RUN_START:
            cur += 1
            peak = max(peak, cur)
        elif ev == RUN_END and cur:
            cur -= 1
    return peak


def invariants(rows: list[dict[str, Any]], *, caps: dict[str, int] | None = None) -> list[str]:
    """对着事件流自检，返回违反的描述（空列表 = 没问题）。

    `caps` 传的是**当前配置里的上限**（0 = 不设）。这一条自检专门抓一个很阴的 bug：
    `_pick` 那种"显式 0 = 不设"的语义一旦被写成 `cfg.get(k) or default`，
    配置文件里明明写着 0，运行时却按默认值在拒——事件流里就会出现
    "上限设成 0 却有一条该上限的拒绝"。这种错只有历史数据能发现。
    """
    out: list[str] = []
    caps = caps or {}

    peak = max_concurrent(rows)
    if peak > 1:
        out.append(f"事件流里有 {peak} 场同时开着 —— 同一时间只可能有一场在跑，"
                   f"房间锁被绕过了")

    seqs = [int(r.get("turn_seq") or 0) for r in rows if r.get("turn_seq")]
    drops = [f"{a}->{b}" for a, b in zip(seqs, seqs[1:]) if b < a]
    if drops:
        out.append(f"turn_seq 出现回退（{len(drops)} 处，如 {drops[0]}）——"
                   f"序号应当只增不减")

    for ev, cap_key in _DENY_FOR_CAP.items():
        if cap_key.split(".")[-1] not in caps:
            continue                      # 配置里没这一项 = 不检查，别猜
        limit = int(caps[cap_key.split(".")[-1]] or 0)
        if limit == 0:
            n = sum(1 for r in rows if r.get("event") == ev)
            if n:
                out.append(f"{cap_key} 设成 0（不设上限），却有 {n} 条 {ev} —— "
                           f"上限被吃成默认值了")

    # 位置检查：第一条 run_start **之前**出现的 turn_pick 才是真的"没有起止记录"。
    # 只看"流里有没有过 run_start"是废判断——第一场记过，后面全算合法。
    first_start = next((i for i, r in enumerate(rows)
                        if r.get("event") == RUN_START), None)
    head = rows if first_start is None else rows[:first_start]
    orphan_picks = sum(1 for r in head if r.get("event") == "turn_pick")
    if orphan_picks:
        out.append(f"{orphan_picks} 条 turn_pick 出现在任何 run_start 之前 —— "
                   f"编排的起止没记全")
    return out
