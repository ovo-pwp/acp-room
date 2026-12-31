"""审计侧栏每 5 秒轮询，只显示最近几条，但总数必须涵盖整份日志。"""

import asyncio
import json

import pytest

from core.audit import Audit


@pytest.fixture
def audit(tmp_path):
    au = Audit(tmp_path)
    for ts, agent, event in [
        (1, "pi", "turn"), (2, "pi", "turn"), (3, "omp", "turn"),
        (4, "pi", "turn"), (5, "pi", "wait"), (6, "omp", "wait"),
    ]:
        au.write(ts=ts, agent=agent, event=event,
                 status="error" if ts == 3 else "ok",
                 decision="deny" if ts == 6 else "allow")
    return au


def test_先筛选后截取且统计不受筛选影响(audit):
    """最后两条都不匹配，若先截断就会误报无记录。"""
    rows, stats = audit.query_with_stats(limit=2, agent="pi", event="turn", since=2)
    assert [r["seq"] for r in rows] == [2, 4]
    assert stats == audit.stats() == {
        "total": 6, "errors": 1, "by_agent": {"pi": 4, "omp": 2},
        "by_decision": {"allow": 5, "deny": 1},
    }
    assert audit.query(limit=2, agent="pi", event="turn") == rows
    assert audit.query(limit=2, agent="pi", event="turn", since=3) == rows[1:]


@pytest.mark.parametrize("limit", [0, -1])
def test_不取明细时仍可拿到全局统计(audit, limit):
    assert audit.query(limit=limit) == []
    rows, stats = audit.query_with_stats(limit=limit)
    assert rows == []
    assert stats["total"] == 6


def test_面板和导出各只解析一遍日志(audit, monkeypatch):
    """读两遍既浪费内存，又会在写入恰好夹在中间时出现计数与明细不符。"""
    loads = json.loads
    calls = 0

    def count_loads(line):
        nonlocal calls
        calls += 1
        return loads(line)

    monkeypatch.setattr(json, "loads", count_loads)
    rows, stats = audit.query_with_stats(limit=2)
    assert calls == stats["total"] == 6
    assert [r["seq"] for r in rows] == [5, 6]
    calls = 0
    text = audit.export_md().read_text(encoding="utf-8")
    assert calls == text.count("\n## ") == 6
    assert "- 条数：6\n" in text and "- 错误：1\n" in text


def test_坏行不妨碍后续读取和重启后续写(tmp_path):
    """断电留下半个汉字，或旧日志里有非对象行，都不应使整个审计失效。"""
    au = Audit(tmp_path)
    au.dir.mkdir(parents=True)
    au.path.write_bytes(b'{"seq": 9}\r\nnull\n[]\n\n{"title": "\xe4\xb8\n{"seq": 4}\n')
    au.write(agent="pi", title="继续")
    rows, stats = au.query_with_stats()
    assert [r["seq"] for r in rows] == [9, 4, 10]
    assert rows[-1]["title"] == "继续"
    assert stats["by_agent"] == {"unknown": 2, "pi": 1}


@pytest.mark.parametrize("tail, seqs", [
    (b'{"seq": 8}', [7, 8, 9]),
    (b'{"title": "\xe4\xb8', [7, 8]),
])
def test_重启后追加不会和没有换行的末条粘连(tmp_path, tail, seqs):
    """末条可能是完整对象，也可能只写出半句，两种情况都要保住新记录。"""
    au = Audit(tmp_path)
    au.dir.mkdir(parents=True)
    original = b'{"seq": 7}\n' + tail
    au.path.write_bytes(original)
    au.write(agent="pi", title="恢复")
    assert au.path.read_bytes().startswith(original + b"\n")
    assert [r["seq"] for r in au.query()] == seqs


def test_损坏的分组字段不影响其他记录或原始日志(tmp_path):
    au = Audit(tmp_path)
    au.dir.mkdir(parents=True)
    raw = (b'{"seq":1,"agent":[],"decision":"deny"}\n'
           b'{"seq":2,"agent":"pi","decision":{}}\n'
           b'{"seq":3,"agent":"pi","decision":"allow"}\n')
    au.path.write_bytes(raw)
    rows, stats = au.query_with_stats()
    assert [r["seq"] for r in rows] == [1, 2, 3]
    assert stats == au.stats()
    assert stats["by_agent"] == {"unknown": 1, "pi": 2}
    assert stats["by_decision"] == {"unknown": 1, "deny": 1, "allow": 1}
    assert "## 3 ·" in au.export_md().read_text(encoding="utf-8")
    assert au.path.read_bytes() == raw


@pytest.mark.parametrize("bad_ts", ['"bad-ts"', "null", "10000000000000000000000000", "1e999"])
def test_坏时间不妨碍后续正常记录展示和导出(tmp_path, bad_ts):
    au = Audit(tmp_path)
    au.dir.mkdir(parents=True)
    raw = ('{"seq":1,"ts":' + bad_ts + '}\n{"seq":2,"ts":1234567890}\n').encode()
    au.path.write_bytes(raw)
    rows, stats = au.query_with_stats()
    assert [r["seq"] for r in rows] == [1, 2]
    json.dumps(rows, allow_nan=False)  # 接口会拒绝无穷或 NaN
    assert stats["total"] == 2
    text = au.export_md().read_text(encoding="utf-8")
    assert "## 1 · 时间未知" in text
    assert "## 2 · 2009-02-" in text
    assert au.path.read_bytes() == raw


def test_写入失败不能只更新权限关联的一半(tmp_path):
    au = Audit(tmp_path)
    au.write(event="permission", pid="p1", agent="pi", turn_seq=42)
    au.write(event="permission", pid="p1", agent="omp", turn_seq="bad-int")
    au.write(event="decision", pid="p1", user_option="yes")
    row, = au.query(event="decision")
    assert (row["agent"], row["turn_seq"]) == ("pi", 42)


@pytest.mark.parametrize("option, outcome, decision", [
    ("a1", {"outcome": "selected", "optionId": "a1"}, "user_allowed"),
    ("__cancel__", {"outcome": "cancelled"}, "user_denied"),
])
def test_人工决定关联到发起审批时的代理和轮次(tmp_path, option, outcome, decision):
    """人点击时房间可能已进入下一轮，归属仍应以申请时为准。"""
    from core.policy import Policy
    from tests.test_room_pacing import wired_room

    room = wired_room()
    room.audit = Audit(tmp_path)
    room.policy = Policy.from_rules({"default_action": "escalate"})
    room.perm_seq, room.perm_waiters, room.seq = 0, {}, 17

    async def respond(card):
        assert card["type"] == "permission" and card["id"] == "perm1"
        assert room.audit.query(event="permission")[0]["turn_seq"] == 17
        room.seq = 18
        assert room.resolve_permission(card["id"], option)
        assert not room.resolve_permission(card["id"], option)

    room.broadcast = respond
    params = {"toolCall": {"kind": "edit", "title": "写文件"},
              "options": [{"optionId": "a1", "kind": "allow_once"}]}
    out = asyncio.run(room._on_permission({"agent": "pi", "params": params}))
    assert out == {"outcome": outcome}
    assert not room.perm_waiters
    row, = room.audit.query(event="decision")
    assert (row["agent"], row["turn_seq"], row["decision"]) == ("pi", 17, decision)
