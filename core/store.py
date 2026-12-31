"""对话落盘：JSONL 追加写 + 载入恢复 + 导出 markdown。

为什么是 JSONL 而不是 SQLite：
- 每条记录独立一行，断电最多丢最后一行，不会把整个库写坏；
- 人可以直接 `tail -f` 看，也可以 `grep`；
- 不用装/迁移/加锁，一个文件就是一份完整历史。

一个房间一个目录：

    data/<room>/
        meta.json       房间元信息（创建时间、cwd、当时的 agent 名单）
        turns.jsonl     一条发言一行
        export.md       导出结果（由 export_md 生成）
"""

from __future__ import annotations

import json
import os
import re
import shutil
import tempfile
import time
from collections.abc import Iterator
from pathlib import Path
from typing import BinaryIO


_BLOCK_SIZE = 64 * 1024


def _lines(fh: BinaryIO, reverse: bool) -> Iterator[bytes]:
    """按块读取物理行。只在拼出完整行之后解码，块边界可以落在多字节字符中间。"""
    if not reverse:
        for raw in fh:
            # bytes.splitlines 兼容旧文件的 CR，且不会误切正文里的 U+2028 等字符。
            yield from raw.splitlines()
        return

    end = fh.seek(0, os.SEEK_END)
    fragments = []
    while end:
        size = min(end, _BLOCK_SIZE)
        end -= size
        fh.seek(end)
        parts = fh.read(size).replace(b"\r", b"\n").split(b"\n")
        # 最左边一截可能跨越多块。先收集片段，遇到行首再拼一次，避免反复复制长正文。
        if len(parts) > 1:
            fragments.append(parts.pop())
            yield b"".join(reversed(fragments))
            fragments.clear()
            yield from reversed(parts[1:])
        fragments.append(parts[0])
    if fragments:
        yield b"".join(reversed(fragments))


def _now_iso() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S%z")


def _md_bytes(text: str) -> bytes:
    # 保留 Path.write_text 原有的系统换行，暂存后直接按字节复制。
    return text.replace("\n", os.linesep).encode("utf-8")


class Store:
    def __init__(self, root: Path, room: str = "main") -> None:
        self.dir = root / "data" / room
        self.dir.mkdir(parents=True, exist_ok=True)
        self.turns_path = self.dir / "turns.jsonl"
        self.meta_path = self.dir / "meta.json"
        self._fh = None

    # ---------- 元信息 ----------

    def write_meta(self, info: dict) -> None:
        """只在房间第一次创建时写，不覆盖已有记录。"""
        if self.meta_path.exists():
            return
        payload = {"created": _now_iso(), **info}
        self.meta_path.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
        )

    def read_meta(self) -> dict:
        if not self.meta_path.exists():
            return {}
        try:
            return json.loads(self.meta_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            return {}

    # ---------- 追加 ----------

    def append(self, turn) -> None:
        """turn 是 room.Turn（有 __dict__）。立即 flush，宁可慢也不丢。"""
        line = (json.dumps(vars(turn), ensure_ascii=False) + "\n").encode("utf-8")
        if self._fh is None:
            self._fh = self.turns_path.open("a+b")
            # 仅首次打开检查末字节。即使断电留了半条，也不能把下一条拼到它上面。
            if self._fh.tell():
                self._fh.seek(-1, os.SEEK_END)
                if self._fh.read(1) != b"\n":
                    line = b"\n" + line
        self._fh.write(line)
        self._fh.flush()
        try:
            os.fsync(self._fh.fileno())
        except OSError:
            pass  # 某些文件系统不支持，忽略

    def close(self) -> None:
        if self._fh:
            self._fh.close()
            self._fh = None

    # ---------- 载入 ----------

    def iter_rows(self, *, reverse: bool = False) -> Iterator[dict]:
        """只跳过损坏的行，包括截断的 UTF-8 字符和非对象记录。"""
        try:
            fh = self.turns_path.open("rb")
        except FileNotFoundError:
            return
        with fh:
            for line in _lines(fh, reverse):
                if not line or line.isspace():
                    continue
                try:
                    row = json.loads(line.decode("utf-8"))
                except (ValueError, RecursionError):
                    continue
                if isinstance(row, dict):
                    yield row

    def load(self, limit: int = 0) -> list[dict]:
        """按原顺序返回历史。正数只取最后几条有效记录，非正数保留全量读取。"""
        if limit <= 0:
            return list(self.iter_rows())
        rows = []
        for row in self.iter_rows(reverse=True):
            rows.append(row)
            if len(rows) == limit:
                break
        rows.reverse()
        return rows

    def clear(self) -> None:
        self.close()
        if self.turns_path.exists():
            # 不删，改名留档。误点清空不该等于永久销毁。
            stamp = time.strftime("%Y%m%d-%H%M%S")
            self.turns_path.rename(self.dir / f"turns-{stamp}.jsonl.bak")
        # 会话映射也要一起作废：历史都留档了，还去 load 旧 session 就串了。
        if self.sessions_path.exists():
            self.sessions_path.rename(self.dir / f"sessions-{time.strftime('%Y%m%d-%H%M%S')}.json.bak")

    # ---------- agent 侧 ACP sessionId ----------

    @property
    def sessions_path(self) -> Path:
        return self.dir / "sessions.json"

    def save_sessions(self, mapping: dict) -> None:
        """agent id -> sessionId。先写临时文件再换名，避免半截文件。"""
        tmp = self.sessions_path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(mapping, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, self.sessions_path)

    def load_sessions(self) -> dict:
        if not self.sessions_path.exists():
            return {}
        try:
            data = json.loads(self.sessions_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            return {}
        return data if isinstance(data, dict) else {}

    # ---------- 导出 ----------

    def export_md(self, path: Path | None = None, title: str = "") -> Path:
        meta = self.read_meta()
        out = path or (self.dir / "export.md")

        lines = [f"# {title or ('对话记录 ' + meta.get('created', ''))}", ""]
        if meta.get("cwd"):
            lines.append(f"- 工作目录：`{meta['cwd']}`")
        if meta.get("agents"):
            names = ", ".join(a.get("name", a.get("id", "?")) for a in meta["agents"])
            lines.append(f"- 参与：{names}")
        # 开头的条数和正文来自同一遍扫描。正文超过 1 MiB 时暂存到房间目录。
        with tempfile.SpooledTemporaryFile(max_size=1024 * 1024, dir=self.dir) as body:
            count = 0
            for count, row in enumerate(self.iter_rows(), start=1):
                body.write(_md_bytes(self._format_turn(row)))
            lines.append(f"- 条数：{count}\n")
            body.seek(0)
            with out.open("wb") as dest:
                dest.write(_md_bytes("\n".join(lines)))
                shutil.copyfileobj(body, dest, length=_BLOCK_SIZE)
        return out

    @staticmethod
    def _format_turn(r: dict) -> str:
        ts = r.get("ts")
        when = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(ts)) if ts else ""
        name = r.get("name", r.get("speaker", "?"))
        badge = []
        # 模型名放最前：复盘「这句为什么这么蠢」时第一眼要找的就是它。
        if r.get("model"):
            badge.append(f"model={r['model']}")
        if r.get("tokens"):
            badge.append(f"{r['tokens']} tok")
        if r.get("ms"):
            badge.append(f"{r['ms'] / 1000:.1f}s")
        # 首字耗时和总耗时一起看才知道慢在哪：前者大是等，后者大是想。
        if r.get("ttft_ms"):
            badge.append(f"首字 {r['ttft_ms'] / 1000:.1f}s")
        # sessionId 前缀：导出稿里也能看出「这条和上一条不是同一个会话」。
        if r.get("session"):
            badge.append(f"sess {str(r['session'])[:8]}")
        if r.get("status") and r["status"] != "ok":
            badge.append(r["status"])
        suffix = f"  ·  {' / '.join(badge)}" if badge else ""
        text = (r.get("text") or "").rstrip()
        return f"\n## {name}  ·  {when}{suffix}\n\n{text}\n"


def safe_name(text: str, limit: int = 40) -> str:
    """把任意标题变成能当文件名的串。"""
    cleaned = re.sub(r'[\\/:*?"<>|\r\n\t]+', "-", text).strip(" -.")
    return (cleaned[:limit] or "room")
