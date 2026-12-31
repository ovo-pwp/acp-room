"""编排准入的判决 —— 纯函数，所以能一条一条问清楚。

这个文件里的断言基本都对应一个"以前问不出的问题"：
四条线散在三个地方时，没人能说清"整场一共几种拒绝、按什么顺序判"。
"""

from core.orchestrate import (RUN_END, RUN_START, Admit, OpenRun, StepGate,
                               TurnGate, admit_step, admit_turn, end_row,
                               from_first_start, invariants, max_concurrent,
                               open_tail, reconcile, start_row)


def row(event, **kw):
    return {"event": event, "turn_seq": kw.pop("turn_seq", 0),
            "agent": kw.pop("agent", "pi"), **kw}


# ---------- 一场能不能再开一步 ----------

def test_没到点就放行():
    assert admit_step(StepGate(elapsed=10, budget_seconds=90,
                              requests=3, max_requests=30)).allow is True


def test_停止优先于预算():
    """人按了停止，界面要说"停了"，不是"到点了"。

    顺序写反的代价很具体：人以为是预算设太紧，去放宽一条根本没触发的线。
    """
    g = StepGate(running=False, elapsed=200, budget_seconds=90)
    d = admit_step(g)
    assert (d.allow, d.rule) == (False, "stopped")


def test_没人可派要说得出为什么没人():
    d = admit_step(StepGate(has_speaker=False))
    assert (d.allow, d.rule) == (False, "no_speaker")
    assert "名册空" in d.detail


def test_墙钟到点():
    d = admit_step(StepGate(elapsed=91, budget_seconds=90))
    assert (d.allow, d.rule, d.event, d.tool) == (False, "run_budget", "run_budget", "budget")
    assert "run_budget_seconds" in d.detail


def test_次数到顶按等号():
    """到顶的那一步不跑：30 次上限就是跑满 30 次后拒第 31 次。"""
    assert admit_step(StepGate(requests=29, max_requests=30)).allow is True
    d = admit_step(StepGate(requests=30, max_requests=30))
    assert (d.allow, d.event) == (False, "run_requests")
    assert "max_requests" in d.detail


def test_上限为0就是永远放行():
    assert admit_step(StepGate(elapsed=9e9, budget_seconds=0,
                              requests=10_000, max_requests=0)).allow is True


# ---------- 这一台能不能派活 ----------

def test_同一台不重入():
    d = admit_turn(TurnGate(busy=True))
    assert (d.allow, d.rule) == (False, "overlap")


def test_冷却没到不派活():
    d = admit_turn(TurnGate(engine_state="unavailable", cooldown_left=27))
    assert (d.allow, d.rule) == (False, "engine")
    assert "不重新起进程" in d.detail


def test_冷却走完就再试一次():
    """判 `cooldown_left` 而不是判 state：只判 state 会把偶发故障判成永久坏掉。"""
    assert admit_turn(TurnGate(engine_state="unavailable", cooldown_left=0)).allow is True
    assert admit_turn(TurnGate(engine_state="ready", cooldown_left=0)).allow is True
    assert admit_turn(TurnGate(engine_state="unknown")).allow is True


def test_重叠优先于冷却():
    """两条都成立时报"还在说"：那个更贴近此刻正在发生的事。"""
    assert admit_turn(TurnGate(busy=True, engine_state="unavailable",
                              cooldown_left=5)).rule == "overlap"


def test_尝试次数上限():
    d = admit_turn(TurnGate(attempts=3, max_attempts=3))
    assert (d.allow, d.event) == (False, "turn_attempt_cap")
    assert d.title == "3/3"
    assert admit_turn(TurnGate(attempts=9, max_attempts=0)).allow is True


def test_判决自带审计骨架():
    """拒绝必须带齐四样，否则审计里只剩一句 fail，事后不知道该放宽哪条线。"""
    d = admit_step(StepGate(elapsed=91, budget_seconds=90))
    kw = d.as_audit_kwargs(agent="pi", turn_seq=7)
    assert kw["event"] and kw["tool"] and kw["title"] and kw["rule"]
    assert kw["decision"] == "deny" and kw["agent"] == "pi" and kw["turn_seq"] == 7
    # 人为停止不是故障，状态要能区分开
    assert Admit(False, rule="stopped", event="run_stopped",
                 tool="t", title="x", detail="y").as_audit_kwargs()["status"] == "cancelled"


# ---------- 一场的起止 ----------

def test_起始行把预算写在场面上():
    r = start_row(mode="free", initiator="person", roster=4,
                  budget_seconds=90, max_requests=0)
    assert r["event"] == RUN_START and r["title"] == "free"
    assert "墙钟 90s" in r["rule"] and "没设" not in r["rule"].replace("请求", "")


def test_收场行带得上为什么收():
    r = end_row(mode="free", steps=12, requests=12, elapsed=36.4, why="墙钟到点")
    assert r["event"] == RUN_END
    assert r["rule"].startswith("墙钟到点｜")
    assert r["ms"] == 36400


# ---------- 对账 ----------

def test_正常收场不留缺口():
    rows = [row(RUN_START, title="free"), row("turn_pick"), row(RUN_END)]
    assert reconcile(rows) == []


def test_没结束的场次能说出停在哪():
    rows = [row(RUN_START, title="free", initiator="person", ts="t1"),
            row("turn_pick"), row("turn_pick"),
            row("turn_blocked", agent="omp")]
    opens = reconcile(rows)
    assert len(opens) == 1
    o = opens[0]
    assert (o.mode, o.steps, o.last_event, o.last_agent) == ("free", 2, "turn_blocked", "omp")


def test_run_end之前的都算进这一场():
    rows = [row(RUN_START, title="round"), row("turn_pick"), row(RUN_END),
            row("turn_pick")]      # 上一场结束后发生的，不属于它
    assert reconcile(rows) == []


def test_第一场之前的老记录不会被误判():
    """历史里有 turn_pick 但那时还没开始记账——不是缺口。"""
    rows = [row("turn_pick"), row(RUN_START, title="free"), row(RUN_END)]
    assert reconcile(rows) == []


def test_两行起止的字段形状():
    assert OpenRun(started_at="x", mode="free").as_dict()["last_event"] == ""


# ---------- 自检 ----------

def test_上限写0却有拒绝说明上限被吃掉了():
    """这条专门抓 `cfg.get(k) or default`：配置写 0（不设），运行时却按默认值在拒。"""
    rows = [row(RUN_START), row("run_requests"), row(RUN_END)]
    bad = invariants(rows, caps={"max_requests": 0})
    assert len(bad) == 1 and "上限被吃成默认值" in bad[0]
    # 没在配置里出现的项目不猜
    assert invariants(rows, caps={}) == []
    assert invariants(rows, caps={"max_requests": 30}) == []


def test_序号回退会被抓():
    rows = [row(RUN_START), row("turn_pick", turn_seq=9), row("turn_pick", turn_seq=3),
            row(RUN_END)]
    assert any("turn_seq 出现回退" in m for m in invariants(rows))


def test_两场均开着不可能():
    rows = [row(RUN_START, ts="a"), row(RUN_START, ts="b")]
    assert any("同一时间只可能有一场" in m for m in invariants(rows))


def test_起止没记全会被抓():
    rows = [row("turn_pick"), row("turn_pick")]
    assert any("run_start" in m for m in invariants(rows))


def test_一切正常时自检是空的():
    rows = [row(RUN_START, title="free"), row("turn_pick"), row("turn_pick"), row(RUN_END)]
    assert invariants(rows, caps={"max_requests": 30, "run_budget_seconds": 90}) == []


# ---------- 检查前怎么切窗口 ----------

def test_编排上线前的历史不参与检查():
    """旧数据不会自己长出起止行。不切掉它们，那条告警永远消不掉。"""
    rows = [row("turn_pick"), row("turn_pick"),
            row(RUN_START, title="free"), row("turn_pick"), row(RUN_END)]
    assert from_first_start(rows) == rows[2:]
    assert invariants(from_first_start(rows)) == []


def test_全是旧历史时什么都不检查():
    """没有一条 run_start = 这段里没跑过可对账的场次，不是"缺口很大"。"""
    assert from_first_start([row("turn_pick"), row(RUN_END)]) == []


def test_对账只看最后一次正常收场之后():
    """崩溃的疤留在历史里，但后来只要收过一次场就说明房间现在是好的。

    不切这一刀，每次开机都在数再也变不了的旧伤疤——告警消不掉，
    真信号（现在这场卡住了）就埋在里面。
    """
    rows = [row(RUN_START), row("turn_pick"),                    # 崩过一次
            row(RUN_START), row("turn_pick"), row(RUN_END),      # 后来正常收场
            row(RUN_START), row("turn_pick")]                    # 现在这场还没合
    assert [o.steps for o in reconcile(open_tail(rows))] == [1]
    # 尾窗口切在一场中间时也一样：头部那半截不属于任何一场可对账的场次
    mid = [row("turn_pick"), row(RUN_START), row("turn_pick"), row(RUN_END)]
    assert reconcile(open_tail(from_first_start(mid))) == []


def test_重叠和没合上是两种病():
    """`max_concurrent` 数的是"同时开着"，只有它才是绝对不该发生的。"""
    assert max_concurrent([row(RUN_START), row("turn_pick"), row(RUN_END)]) == 1
    assert max_concurrent([row(RUN_START), row(RUN_START), row(RUN_END)]) == 2
    # 一场崩了没合上，后来那场正常收场：重叠没发生过
    assert max_concurrent([row(RUN_START), row(RUN_START), row(RUN_END), row(RUN_END)]) == 2
    assert max_concurrent([]) == 0
