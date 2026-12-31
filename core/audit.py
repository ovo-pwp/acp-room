"""审计落盘：JSONL 追加写 + 查询 + 统计 + Markdown 导出。

为什么和 turns.jsonl 一样用 JSONL：
- 每条记录独立一行，断电最多丢最后一行；
- 人可以直接 tail -f / grep；
- 不用建表、迁移或锁库。

故障隔离是硬约束：write 失败只 log，不向上抛，主流程继续。
"""

from __future__ import annotations

import json
import math
import os
import sys
import threading
import time
from collections import Counter, deque
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from core.gui_log import log


class _Stats:
    """全量统计与筛选分开，侧栏只显示最近几条，计数仍覆盖整份日志。"""

    def __init__(self) -> None:
        self.total = self.errors = 0
        self.by_agent = Counter()
        self.by_decision = Counter()

    def add(self, row: dict) -> None:
        self.total += 1
        if row.get("status") == "error":
            self.errors += 1
        self.by_agent[row.get("agent", "unknown")] += 1
        self.by_decision[row.get("decision", "unknown")] += 1

    def as_dict(self) -> dict:
        return {
            "total": self.total,
            "by_agent": dict(self.by_agent),
            "by_decision": dict(self.by_decision),
            "errors": self.errors,
        }


class _WriteResult:
    """让同一个 write 既能 await，也能在同步 resolve_permission 里直接调用。"""

    def __await__(self):
        if False:
            yield None
        return None


class Audit:
    def __init__(self, root: Path, room: str = "main") -> None:
        self.dir = Path(root) / "data" / room
        self.path = self.dir / "audit.jsonl"
        self._lock = threading.Lock()
        self._seq: int | None = None
        self._pending_permissions: dict[str, tuple[str, int]] = {}

    def write(self, **fields: Any) -> _WriteResult:
        """写一条审计记录。异步 await 或同步调用都可以，失败永不抛。"""
        try:
            self._append(fields)
        except Exception as exc:
            log(f"[audit] write failed: {exc}")
        return _WriteResult()

    def _append(self, fields: dict[str, Any]) -> None:
        with self._lock:
            # 决定的归属和落盘顺序一致，不能在拿锁前读到另一线程的半条申请。
            row = self._normalize(fields)
            seq = self._seq if self._seq is not None else self._last_seq() + 1
            row["seq"] = seq
            self.path.parent.mkdir(parents=True, exist_ok=True)
            line = json.dumps(row, ensure_ascii=False)
            with open(self.path, "a+b") as fh:
                # 进程中断可能留下没有换行符的末条，别把重启后的第一条拼到它后面。
                if self._seq is None and fh.tell():
                    fh.seek(-1, os.SEEK_END)
                    if fh.read(1) != b"\n":
                        line = "\n" + line
                fh.write((line + "\n").encode("utf-8"))
                fh.flush()
                try:
                    os.fsync(fh.fileno())
                except OSError:
                    pass
            self._seq = seq + 1

            # 只在成功写入后登记，避免失败的申请覆盖原有归属。
            pid = fields.get("pid")
            if pid and row["event"] == "permission" and row["status"] == "pending":
                self._pending_permissions[pid] = (row["agent"], row["turn_seq"])
            elif pid and row["event"] in ("decision", "permission"):
                self._pending_permissions.pop(pid, None)

    def _normalize(self, fields: dict[str, Any]) -> dict[str, Any]:
        fields = dict(fields)
        user_option = fields.pop("user_option", None)
        pid = fields.pop("pid", None)

        event = fields.get("event") or "tool_call"
        agent = fields.get("agent")
        turn_seq = fields.get("turn_seq")

        if pid:
            owner, turn = self._pending_permissions.get(pid, ("unknown", 0))
            agent = agent or owner
            turn_seq = turn_seq if turn_seq is not None else turn

        if user_option is not None:
            decision = "user_denied" if user_option == "__cancel__" else "user_allowed"
            rule = fields.get("rule") or f"user selected {user_option}"
        else:
            decision = fields.get("decision") or "auto_allow"
            rule = fields.get("rule") or "unknown"
        status = fields.get("status") or "pending"
        if event == "tool_result" and status == "in_progress":
            status = "pending"
        elif event == "tool_result" and status == "completed":
            status = "ok"
        elif event == "tool_result" and status == "failed":
            status = "error"

        return {
            "ts": float(fields.get("ts") or time.time()),
            "agent": str(agent or "unknown"),
            "turn_seq": int(turn_seq or 0),
            "event": str(event),
            "tool": str(fields.get("tool") or "unknown"),
            "title": str(fields.get("title") or ""),
            "status": str(status),
            "decision": str(decision),
            "rule": str(rule),
            "initiator": str(fields.get("initiator") or "person"),
            "ms": int(fields.get("ms") or 0),
            "ttft_ms": int(fields.get("ttft_ms") or 0),
            # 产出这条记录的 ACP 会话。必须在这里显式保留：_normalize 是白名单，
            # 不在名单里的 kwarg 会被静默丢掉——曾经 session= 就是这么消失的，
            # 于是「每条发言都留痕」变成「留痕里看不出是哪次会话」。
            # 上下文是否在某一轮被清零，只有这个字段能回答。
            "session": str(fields.get("session") or ""),
        }

    def _iter_rows(self) -> Iterator[dict]:
        try:
            with open(self.path, "rb") as fh:
                for line in fh:
                    if not line.strip():
                        continue
                    try:
                        # 按行解码，断电截断的多字节字符只影响它所在的那条。
                        row = json.loads(line.decode("utf-8"))
                    except ValueError:  # 包括 JSONDecodeError 和 UnicodeDecodeError
                        continue
                    if not isinstance(row, dict):
                        continue
                    # 单个字段损坏仍保留这条记录，避免统计键不可哈希或接口拒绝非有限数。
                    for key in ("agent", "decision"):
                        if key in row and not isinstance(row[key], str):
                            row[key] = "unknown"
                    ts = row.get("ts")
                    if isinstance(ts, float) and not math.isfinite(ts):
                        row["ts"] = None
                    yield row
        except FileNotFoundError:
            return
        except OSError as exc:
            log(f"[audit] read failed: {exc}")

    def _last_seq(self) -> int:
        last = 0
        for row in self._iter_rows():
            try:
                last = max(last, int(row.get("seq", 0)))
            except (TypeError, ValueError, OverflowError):
                continue
        return last

    def _recent(
        self,
        limit: int,
        agent: str | None,
        event: str | None,
        since: float | None,
        stats: _Stats | None = None,
    ) -> list[dict]:
        # 不按行数预分配，也不保留被过滤掉的记录。
        rows = deque(maxlen=max(0, min(limit, sys.maxsize)))
        since_ts = float(since) if since is not None else None
        for row in self._iter_rows():
            if stats is not None:
                stats.add(row)
            if agent is not None and row.get("agent") != agent:
                continue
            if event is not None and row.get("event") != event:
                continue
            if since_ts is not None:
                try:
                    if not (float(row.get("ts", 0)) >= since_ts):
                        continue
                except (TypeError, ValueError, OverflowError):
                    continue
            rows.append(row)
        return list(rows)

    def query(
        self,
        limit: int = 200,
        agent: str | None = None,
        event: str | None = None,
        since: float | None = None,
    ) -> list[dict]:
        if limit <= 0:
            return []
        return self._recent(limit, agent, event, since)

    def query_with_stats(
        self,
        limit: int = 200,
        agent: str | None = None,
        event: str | None = None,
        since: float | None = None,
    ) -> tuple[list[dict], dict]:
        """一次扫描同时取得最近的匹配记录和全局统计。"""
        stats = _Stats()
        rows = self._recent(limit, agent, event, since, stats)
        return rows, stats.as_dict()

    def stats(self) -> dict:
        stats = _Stats()
        for row in self._iter_rows():
            stats.add(row)
        return stats.as_dict()

    def export_md(self, title: str = "审计日志") -> Path:
        counts = _Stats()
        body = []
        for row in self._iter_rows():
            counts.add(row)
            ts = row.get("ts")
            try:
                # localtime(None) 会显示导出时刻，不能用它冒充事件时间。
                when = ("时间未知" if ts is None else
                        time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(ts)))
            except (TypeError, ValueError, OverflowError, OSError):
                when = "时间未知"
            body.append(
                f"## {row.get('seq')} · {when} · {row.get('agent')} · "
                f"{row.get('event')} · {row.get('decision')}"
            )
            body.append("")
            body.append(json.dumps(row, ensure_ascii=False, indent=2))
            body.append("")
        stats = counts.as_dict()
        lines = [f"# {title}", ""]
        lines.append(f"- 条数：{stats['total']}")
        lines.append(f"- 按 agent：{json.dumps(stats['by_agent'], ensure_ascii=False)}")
        lines.append(f"- 按 decision：{json.dumps(stats['by_decision'], ensure_ascii=False)}")
        lines.append(f"- 错误：{stats['errors']}")
        lines.append("")
        lines.extend(body)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        out = self.path.with_name("audit.md")
        out.write_text("\n".join(lines), encoding="utf-8")
        return out

    def close(self) -> None:
        pass
