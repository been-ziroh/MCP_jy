"""Response times per tool from the server's log lines (stdin): calls, errors, and p50 / p95 / max of the whole call,
the query, the wait for a database slot and the workbook. Usage: docker compose logs --no-log-prefix | data-mcp-stats"""

from __future__ import annotations

import json
import sys
from collections import defaultdict
from typing import Any

PARTS = ("elapsed_ms", "db_ms", "queue_ms", "file_ms")
NAMES = {"elapsed_ms": "전체", "db_ms": "DB", "queue_ms": "대기", "file_ms": "엑셀"}


def entries(lines: Any) -> list[dict[str, Any]]:
    out = []
    for line in lines:
        start = line.find('{"event": "tool_call"')
        if start < 0:
            continue
        try:
            out.append(json.loads(line[start:]))
        except ValueError:
            continue
    return out


def pct(values: list[int], p: float) -> int:
    values = sorted(values)
    return values[min(len(values) - 1, int(p * len(values)))] if values else 0


def report(calls: list[dict[str, Any]]) -> str:
    by_tool: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for c in calls:
        by_tool[c.get("tool", "?")].append(c)
    head = f"{'툴':<28}{'호출':>6}{'오류':>6}  " + "  ".join(f"{NAMES[p]} p50/p95/max" for p in PARTS)
    lines = [head]
    for tool, cs in sorted(by_tool.items(), key=lambda kv: -pct([c.get("elapsed_ms", 0) for c in kv[1]], 0.95)):
        errors = sum(1 for c in cs if c.get("code") != "OK")
        cells = []
        for p in PARTS:
            vs = [c[p] for c in cs if isinstance(c.get(p), int)]
            cells.append(f"{pct(vs, .5):>6}/{pct(vs, .95):>6}/{max(vs, default=0):>6}" if vs else f"{'-':>20}")
        lines.append(f"{tool:<28}{len(cs):>6}{errors:>6}  " + "  ".join(cells))
    return "\n".join(lines)


def main() -> None:
    calls = entries(sys.stdin)
    print(report(calls) if calls else "툴 호출 로그가 없습니다.")
