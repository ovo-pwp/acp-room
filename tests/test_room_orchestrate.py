"""编排框架接到房间上的那三处：一场的起止、开机对账、快照里那个字段。

纯函数部分在 `tests/test_orchestrate.py`，这里只验"接线"——
`room.py` 把判决变成审计行和界面字段的那一段。之所以值得单独一层：
起止两行漏写任何一行，事后对账就只会说"没跑过"，而运行时一切看起来正常。
"""

import asyncio
import json
import time
from pathlib import Path

import room as room_mod
from core.orchestrate import RUN_END, RUN_START

CFG = {
    "cwd": ".",
    "room": "main",
    "agents": [{"id": "pi", "cmd": ["x"]}, {"id": "omp", "cmd": ["x"]}],
    # 三条计数全写 0（= 不设），这样"配置 0 却有拒绝"这条自检在测试里是真的可判定：
    # 一旦房间按默认值 30 去拒，自检就会报出来。
    "conversation": {"mode": "free", "max_per_agent": 0, "run_budget_seconds": 0,
                     "max_requests": 0, "max_wakes_per_agent": 0, "max_executions": 0},
}


def make_root(tmp: Path, rows: list[dict] = ()) -> Path:
    (tmp / "data" / "main").mkdir(parents=True, exist_ok=True)
    (tmp / "config.json").write_text(json.dumps(CFG), encoding="utf-8")
    if rows:
        (tmp / "data" / "main" / "audit.jsonl").write_text(
            "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows),
            encoding="utf-8")
    return tmp


def row(event, **kw):
    return {"event": event, "agent": kw.pop("agent", "pi"),
            "turn_seq": kw.pop("turn_seq", 0), **kw}


def build(tmp: Path, rows=()):
    return room_mod.Room(make_root(tmp, list(rows)))


# ---------- 开机对账 ----------

def test_上一场没合上时说得出具体的形状(tmp_path):
    r = build(tmp_path, [row(RUN_START, title="free", ts=1.0, initiator="person"),
                         row("turn_pick", agent="pi"),
                         row("turn_ok", agent="omp", title="半句")])
    assert len(r.orchestr["interrupted"]) == 1
    o = r.orchestr["interrupted"][0]
    assert (o["mode"], o["last_event"], o["last_agent"], o["steps"]) == (
        "free", "turn_ok", "omp", 1)
    # 光记在内存里不够：进程是"事后"才需要这条的，日志也要有。
    rec = r.audit.query(event="orchestr_reconcile")
    assert len(rec) == 1 and "turn_ok" in rec[0]["rule"]


def test_正常收场就不打扰(tmp_path):
    r = build(tmp_path, [row(RUN_START, title="free"), row("turn_pick"), row(RUN_END)])
    assert r.orchestr["interrupted"] == []
    assert r.orchestr["violations"] == []
    assert r.audit.query(event="orchestr_reconcile") == []


def test_编排上线前的旧历史不报永久假警(tmp_path):
    """老审计里有 turn_pick 却没有 run_start：那是功能上线前的正常状态。

    这条断言防的是一个很容易顺手写出来的错：直接对整份审计跑自检，
    于是每次开机都报"起止没记全"，而它永远消不掉——真信号就埋在里面了。
    """
    r = build(tmp_path, [row("turn_pick"), row("turn_ok"), row("turn_pick")])
    assert r.orchestr["violations"] == []
    assert r.orchestr["interrupted"] == []


def test_配置写0却有拒绝说明上限被吃成默认值(tmp_path):
    """CFG 里 max_requests 明确写 0（不设），历史里却有一条 run_requests。"""
    r = build(tmp_path, [row(RUN_START, title="free"), row("run_requests"),
                         row(RUN_END)])
    assert any("max_requests" in m for m in r.orchestr["violations"])
    assert r.audit.query(event="orchestr_selfcheck")


# ---------- 一场的起止 ----------

def test_每一步都计入本场步数(tmp_path):
    """`run_steps` 在 `_execute` 里加一 —— 它是所有模式唯一的出口。

    放在两处循环里各数一遍是原来那套写法的病：加第三条线时只补一处。
    """
    from tests.test_room_engines import healthy_room
    r, _rec = healthy_room()
    asyncio.run(r._execute("pi", "你怎么看"))
    asyncio.run(r._execute("pi", "再看一眼"))
    assert r.run_steps == 2


def test_一场跑完留下起止两行(tmp_path):
    """起止必须成对：少一行，事后就分不清"没跑过"和"跑挂了"。"""
    r = build(tmp_path)
    calls = []

    async def fake_turn(aid, note="", initiator="person"):
        calls.append(aid)
        # 扮演真正的 `_execute`：它每被派一次活就把 run_steps 加一，
        # 起始终两行里的「几步」就是从这个数取的。
        r.run_steps += 1
        return room_mod.Turn(seq=1, speaker=aid, name=aid, text="在",
                             ts=0.0, status="ok")

    # 不 spawn 进程：发言本身换成一个记账的假回合，测的是 run() 的边界记账。
    # 切成轮询模式：自由发言会自己往下串第二步（那是 turntaking 的事，不是这里的），
    # 起止两行要在**两种模式**都对，所以先钉住一条最短的路径。
    r.conv_mode = "round"
    r._one_turn = fake_turn
    r.parallel = False
    asyncio.run(r.run(speakers=["pi"], rounds=1))
    assert len(calls) == 1
    starts = r.audit.query(event=RUN_START)
    ends = r.audit.query(event=RUN_END)
    assert len(starts) == len(ends) == 1
    assert "2 人在场" in starts[0]["rule"] and "没设预算" in starts[0]["rule"]
    assert "1步/" in ends[0]["title"]


def test_收场原因进run_end那一行(tmp_path):
    """墙钟到点收场：run_end 那一行要带上「为什么收」。"""
    r = build(tmp_path)
    r.conv_mode = "round"
    r.parallel = False
    r.run_budget = 1

    async def slow_turn(aid, note="", initiator="person"):
        r.run_steps += 1
        # run() 入口会把 run_started 设成当下，所以只能在回合里把这场"跑过"那条线：
        # 下一轮入口的判决才会判成"到点"，而不是被轮数用完正常结束。
        r.run_started = time.time() - 5
        return room_mod.Turn(seq=1, speaker=aid, name=aid, text="在",
                             ts=0.0, status="ok")

    r._one_turn = slow_turn
    asyncio.run(r.run(speakers=["pi"], rounds=3))
    ends = r.audit.query(event=RUN_END)
    assert "> 1s" in ends[-1]["rule"]
    assert r.audit.query(event="run_budget")[-1]["decision"] == "deny"


def test_停止走同一个判决(tmp_path):
    """`running` 关掉后不许再把场悄悄结掉——它和预算走同一个入口。

    以前轮询循环自己写 `if not self.running: return`：直接 return 时
    `run_end` 里那句"为什么收"是空的，事后只看得到一场跑了一半就没了。
    """
    r = build(tmp_path)

    async def stop_after_one(aid, note="", initiator="person"):
        r.running = False
        r.run_steps += 1
        return room_mod.Turn(seq=1, speaker=aid, name=aid, text="在",
                             ts=0.0, status="ok")

    r.conv_mode = "round"
    r._one_turn = stop_after_one
    r.parallel = False
    asyncio.run(r.run(speakers=["pi"], rounds=3))
    stopped = r.audit.query(event="run_stopped")
    assert len(stopped) == 1 and stopped[0]["decision"] == "deny"
    ends = r.audit.query(event=RUN_END)
    assert "已被停止" in ends[0]["rule"]


def test_正常聊完不算拒绝(tmp_path):
    """`batch is None` 是 turntaking 说"没人该再说了"，不该播一条「这场停了」。

    这条锁的是一个很自然的写法：把循环里那句 `if batch is None: break`
    也塞进准入判决，于是每次正常聊完都多一条拒绝事件和一条播报。
    """
    r = build(tmp_path)          # CFG 里就是 free 模式

    async def say(aid, note="", initiator="person"):
        text = "就这样，我没有别的要补的。"
        r.run_steps += 1
        r.transcript.append(room_mod.Turn(seq=r.seq + 1, speaker=aid, name=aid,
                                          text=text, ts=0.0, status="ok"))
        return room_mod.Turn(seq=r.seq + 1, speaker=aid, name=aid, text=text,
                             ts=0.0, status="ok")

    r._one_turn = say
    asyncio.run(r.run(speakers=["pi"], rounds=3))
    assert r.run_steps >= 1
    assert r.audit.query(event="run_stopped") == []
    assert r.audit.query(event="run_no_speaker") == []


def test_快照带编排结果(tmp_path):
    r = build(tmp_path, [row(RUN_START, title="free"), row("turn_pick")])
    assert r.snapshot()["orchestr"]["interrupted"], "界面要能说出上次卡在哪一步"
