"""用临时房间验证历史恢复、尾部查询和导出。"""

import json
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from core.store import Store


def encoded(row):
    return json.dumps(row, ensure_ascii=False).encode("utf-8")


def test_empty_room(tmp_path):
    store = Store(tmp_path)
    assert store.load() == store.load(limit=1) == []
    assert store.export_md(title="空房").read_text(encoding="utf-8") == "# 空房\n\n- 条数：0\n"
    assert not store.turns_path.exists()


@pytest.mark.parametrize("sep", [b"\n", b"\r\n", b"\r"])
def test_load_counts_valid_rows_and_preserves_text(tmp_path, sep):
    store = Store(tmp_path)
    rows = [
        {"seq": 1},
        {"seq": 2, "text": "正文\u2028含\u2029分隔符\x85", "attachments": [{"id": "x"}]},
        {"seq": 3, "text": "中🙂" * 40_000},
        {"seq": 4, "model": "m", "session": "abc"},
    ]
    store.turns_path.write_bytes(sep.join([
        encoded(rows[0]), b"", encoded(rows[1]), b"null", b"3", b"[]",
        encoded(rows[2]), b"bad json", b"  ", encoded(rows[3]), b'{"text":"\xe4\xb8',
    ]))
    assert list(store.iter_rows()) == store.load() == store.load(limit=-1) == rows
    for n in (1, 2, 3, 4, 5, 10**30):
        assert store.load(limit=n) == rows[-n:]


def test_limited_read_stops_parsing_once_enough_rows_are_found(tmp_path):
    store = Store(tmp_path)
    store.turns_path.write_bytes(b'{"seq":1}\n' * 50_000 + b'{"seq":2}\n{"seq":3}')
    with patch("core.store.json.loads", wraps=json.loads) as parse:
        assert store.load(limit=2) == [{"seq": 2}, {"seq": 3}]
        assert parse.call_count == 2


@pytest.mark.parametrize("tail", [b"", b"\n", b'\n{"text":"\xe4\xb8'])
def test_first_append_after_restart_keeps_records_separate(tmp_path, tail):
    store = Store(tmp_path)
    original = b'{"seq":1}' + tail
    store.turns_path.write_bytes(original)
    try:
        store.append(SimpleNamespace(seq=2, text="新消息"))
        store.append(SimpleNamespace(seq=3))
    finally:
        store.close()
    assert store.turns_path.read_bytes().startswith(original)
    assert store.load() == [{"seq": 1}, {"seq": 2, "text": "新消息"}, {"seq": 3}]


def test_export_keeps_markdown_format_and_counts_only_valid_rows(tmp_path):
    store = Store(tmp_path)
    store.write_meta({"created": "今天", "agents": [{"name": "Pi"}, {"id": "qa"}]})
    first = {"speaker": "pi", "text": "第一条   ", "model": "m", "tokens": 3,
             "ms": 1500, "ttft_ms": 300, "session": "123456789", "status": "wait"}
    second = {"name": "QA", "text": "回答\n" * 180_000}
    store.turns_path.write_bytes(b"\n".join([encoded(first), b"[]", b"\xff", encoded(second)]))
    out = tmp_path / "对话.md"
    assert store.export_md(out) == out
    assert out.read_text(encoding="utf-8") == (
        "# 对话记录 今天\n\n- 参与：Pi, qa\n- 条数：2\n"
        "\n## pi  ·    ·  model=m / 3 tok / 1.5s / 首字 0.3s / sess 12345678 / wait\n"
        "\n第一条\n\n## QA  ·  \n\n" + second["text"]
    )
