"""房间框架 —— 「一间房」到底由什么决定。

这里锁的都是**兼容**和**边界**，不是花哨功能：
旧配置必须逐字节得到今天的行为，名册只能是子集，历史目录只能有一个出口。
"""

import pytest

from core.channels import (LEGACY_ID, Channel, find, from_config, legacy,
                           summary)

ALL = ["claude", "codex", "gemini", "omp"]


# ---------- 兼容 ----------

def test_没有channels字段时合成一间继承一切的房():
    """旧配置的行为不能变：目录还是 data/main，名册还是全部人。"""
    chs = from_config({"agents": [{"id": a} for a in ALL]})
    assert len(chs) == 1
    ch = chs[0]
    assert (ch.id, ch.data_dir, ch.agent_ids, ch.cwd) == (LEGACY_ID, "main", (), "")
    assert ch.roster(ALL) == ALL


def test_旧的room名字就是默认房的id():
    """`"room": "work"` 今天的作用就是 `data/work/`，搬过来不能换目录。"""
    assert from_config({"room": "work"})[0].data_dir == "work"


def test_空channels列表不算配置错():
    """写 `"channels": []` 的人想表达的是"我没有别的房"，不是"我要一间叫空串的房"。"""
    assert from_config({"channels": []})[0].id == LEGACY_ID


def test_目录名可以和历史分开():
    """改名最容易丢历史，所以留一个显式的口子，而不是让人去复制目录。"""
    ch = Channel(id="review", dir_name="main")
    assert ch.data_dir == "main" and ch.id == "review"


# ---------- 名册 ----------

def test_名册是顶层的子集():
    ch = Channel(id="work", agent_ids=("codex", "claude"))
    assert ch.roster(ALL) == ["claude", "codex"]


def test_发言顺序按顶层不按房里写法():
    """房只决定"谁在场"；顺序是名册的事，两件事混一处就没人知道该改哪。"""
    a = Channel(id="x", agent_ids=("omp", "claude")).roster(ALL)
    assert a == ["claude", "omp"]


def test_点了不存在的人要单独报出来():
    """`roster` 会静默过滤，症状是"配置四个人界面上三个"且没人说为什么。"""
    ch = Channel(id="work", agent_ids=("claude", "ghost"))
    assert ch.roster(ALL) == ["claude"]
    assert ch.missing_ids(ALL) == ["ghost"]


def test_全部在场时没有缺失():
    assert Channel(id="work").missing_ids(ALL) == []


# ---------- 覆盖与继承 ----------

def test_发言口径只覆盖写出来的那几项():
    top = {"mode": "free", "max_per_agent": 3, "run_budget_seconds": 90}
    ch = Channel(id="vote", conversation={"mode": "round", "max_per_agent": 8})
    merged = ch.merged_conversation(top)
    assert merged == {"mode": "round", "max_per_agent": 8, "run_budget_seconds": 90}


def test_顶层没有conversation时也不炸():
    assert Channel(id="x", conversation={"mode": "round"}).merged_conversation(None) \
        == {"mode": "round"}


def test_没设cwd时交给房间自己继承():
    """空串是"继承"的信号，不是一个路径。room 那边判空才决定要不要解析。"""
    assert Channel(id="x").cwd == ""


# ---------- 取房 ----------

def test_不指名时取第一间():
    chs = from_config({"channels": [{"id": "work"}, {"id": "home"}]})
    assert find(chs, None).id == "work"
    assert find(chs, "").id == "work"
    assert find(chs, "home").id == "home"


def test_取不到时报错要把现有房间列出来():
    chs = from_config({"channels": [{"id": "work"}, {"id": "home"}]})
    with pytest.raises(KeyError) as e:
        find(chs, "nope")
    assert "work" in str(e.value) and "nope" in str(e.value)


def test_重复id当场失败而不是后写覆盖():
    """两房同 id = 同一份历史被两个名册来回写，而且这是手抄配置最常见的错。"""
    with pytest.raises(ValueError):
        from_config({"channels": [{"id": "work"}, {"id": "work"}]})


def test_没有id的那条报错说清是哪条():
    with pytest.raises(ValueError) as e:
        from_config({"channels": [{"name": "工作间"}]})
    assert "工作间" in str(e.value)


# ---------- 给界面的那份 ----------

def test_列表里带上缺人和实际名册():
    chs = from_config({"channels": [{"id": "work", "agents": ["claude", "ghost"]},
                                    {"id": "all"}]})
    rows = summary(chs, ALL)
    assert rows[0]["roster"] == ["claude"] and rows[0]["missing_agents"] == ["ghost"]
    assert "ghost" in rows[0]["warn"]
    assert rows[1]["inherits_all"] is True and rows[1]["warn"] == ""


def test_界面那一份不含下划线字段():
    rows = summary(from_config({"channels": [{"id": "work"}]}), ALL)
    assert all(not k.startswith("_") for k in rows[0])


def test_legacy_与from_config在没有channels时同值():
    cfg = {"room": "chat"}
    assert legacy(cfg) == from_config(cfg)[0]
