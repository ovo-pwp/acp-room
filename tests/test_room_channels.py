"""房间框架接到真房间上的那几处：名册、目录、口径、额外规则。

`tests/test_channels.py` 测的是值对象本身；这里测的是**接线**——
`Room.__init__` 有没有真的按房间挑人、按房间落盘。
"""

import json

import room as room_mod
from tests.test_room_orchestrate import CFG

ALL_IDS = ["claude", "codex", "gemini"]

TWO_ROOMS = {
    **CFG,
    "cwd": ".",
    "channels": [
        {"id": "work", "name": "工作间", "agents": ["claude", "codex"],
         "cwd": "src", "instructions": "只谈代码，不要闲聊。",
         "conversation": {"mode": "round", "max_per_agent": 8}},
        {"id": "review", "name": "评审间", "agents": ["gemini"],
         "conversation": {"mode": "round"}},
    ],
}


def cfg_with(tmp, cfg: dict):
    (tmp / "data" / "main").mkdir(parents=True, exist_ok=True)
    (tmp / "config.json").write_text(json.dumps(cfg), encoding="utf-8")


def build(tmp, cfg, cid=None):
    cfg_with(tmp, cfg)
    return room_mod.Room(tmp, cid)


# ---------- 兼容 ----------

def test_没有channels时行为逐字节不变(tmp_path):
    r = build(tmp_path, {**CFG, "agents": [{"id": a, "cmd": ["x"]} for a in ALL_IDS]})
    assert r.channel.id == "main" and r.dir_name == "main"
    assert list(r.specs) == ALL_IDS
    assert r.conv_mode == "free"
    assert r.preamble == room_mod.PREAMBLE


def test_旧的room字段还是目录名(tmp_path):
    cfg = {**CFG, "room": "chat", "agents": [{"id": a, "cmd": ["x"]} for a in ALL_IDS]}
    assert build(tmp_path, cfg).dir_name == "chat"


# ---------- 名册 ----------

def test_一间房只带自己要的人(tmp_path):
    cfg = {**TWO_ROOMS, "agents": [{"id": a, "cmd": ["x"]} for a in ALL_IDS]}
    r = build(tmp_path, cfg, "work")
    assert list(r.specs) == ["claude", "codex"]      # 顺序仍按顶层
    assert list(build(tmp_path, cfg, "review").specs) == ["gemini"]


def test_不在名册里的人不进自动派发(tmp_path):
    """`order` 是轮询模式的发言顺序，也是 `_roster()` 的来源。"""
    cfg = {**TWO_ROOMS, "agents": [{"id": a, "cmd": ["x"]} for a in ALL_IDS]}
    r = build(tmp_path, cfg, "work")
    assert r.order == ["claude", "codex"]
    assert [a for a, _ in r._roster()] == ["claude", "codex"]


def test_点了不存在的人会说出来而不是静默少一个(tmp_path):
    cfg = {**TWO_ROOMS, "agents": [{"id": "claude", "cmd": ["x"]}]}
    r = build(tmp_path, cfg, "work")
    assert r.channel_missing == ["codex"]
    row = [c for c in r.snapshot()["channels"] if c["id"] == "work"][0]
    assert row["missing_agents"] == ["codex"] and "codex" in row["warn"]


# ---------- 目录 / 口径 / 规则 ----------

def test_每间房自己的目录(tmp_path):
    cfg = {**TWO_ROOMS, "agents": [{"id": a, "cmd": ["x"]} for a in ALL_IDS]}
    assert build(tmp_path, cfg, "work").store.dir.name == "work"
    assert build(tmp_path, cfg, "review").audit.path.parent.name == "review"


def test_房只覆盖写出来的那几项(tmp_path):
    """顶层是 free + 单人 3 次；工作间写 round + 8 次，预算和叫醒数必须原样继承。"""
    cfg = {**TWO_ROOMS, "agents": [{"id": a, "cmd": ["x"]} for a in ALL_IDS],
           "conversation": {"mode": "free", "max_per_agent": 3,
                            "run_budget_seconds": 90, "max_requests": 30}}
    r = build(tmp_path, cfg, "work")
    assert (r.conv_mode, r.conv_max_per_agent) == ("round", 8)
    assert (r.run_budget, r.run_counts.max_requests) == (90, 30)
    # 没点名的那间只改 mode，其余也继承
    assert build(tmp_path, cfg, "review").conv_max_per_agent == 3


def test_房的工作目录覆盖顶层(tmp_path):
    cfg = {**TWO_ROOMS, "agents": [{"id": a, "cmd": ["x"]} for a in ALL_IDS]}
    r = build(tmp_path, cfg, "work")
    assert r.cwd.replace("\\", "/").endswith("/src")
    assert r.specs["claude"].cwd.replace("\\", "/").endswith("/src")


def test_额外规则每轮都发(tmp_path):
    cfg = {**TWO_ROOMS, "agents": [{"id": a, "cmd": ["x"]} for a in ALL_IDS]}
    r = build(tmp_path, cfg, "work")
    assert "只谈代码" in r.preamble and r.preamble.startswith(room_mod.PREAMBLE)


def test_默认房没有额外规则(tmp_path):
    cfg = {**TWO_ROOMS, "agents": [{"id": a, "cmd": ["x"]} for a in ALL_IDS]}
    assert build(tmp_path, cfg, "review").preamble == room_mod.PREAMBLE
