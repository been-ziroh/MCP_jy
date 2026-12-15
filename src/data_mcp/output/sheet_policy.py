"""What the workbook shows the user (sheet_policy.yaml): internal IDs and codes are hidden, code values read in Korean.

Applied only when the sheet is written — tool results keep every column, so name lookups and the model still see IDs.
A column list the user named is hidden the same way — IDs never reach the sheet.
"""

from __future__ import annotations

from functools import cache
from pathlib import Path
from typing import Any

import yaml

_FILE = Path(__file__).with_name("sheet_policy.yaml")


@cache
def _policy() -> dict[str, Any]:
    return yaml.safe_load(_FILE.read_text(encoding="utf-8")) or {}


def is_hidden(tool: str, name: str) -> bool:
    h = _policy()["hidden"]
    if name in h["business_numbers"] or name in h["tool_business_numbers"].get(tool, ()):
        return False
    if name == "id" and tool in h["record_number_tools"]:
        return False
    return name in h["columns"] or name.endswith(h["suffix"])


def hide(tool: str, columns: list[dict[str, str]], rows: list[list[Any]]) -> tuple[list[dict[str, str]], list[list[Any]]]:
    keep = [i for i, c in enumerate(columns) if not is_hidden(tool, c["name"])]
    return [columns[i] for i in keep], [[row[i] for i in keep] for row in rows]


def value_names(column: str) -> dict[str, str]:
    """Code → Korean name for a column every tool shares (`values`)."""
    return dict((_policy().get("values") or {}).get(column) or {})


def map_values(tool: str, columns: list[dict[str, str]], rows: list[list[Any]]) -> list[list[Any]]:
    """Code values → Korean names (the tool's own map first); unknown codes keep the code (lists and comma-joined codes map per code)."""
    values: dict[str, dict[str, str]] = {**(_policy().get("values") or {}), **(_policy().get("tool_values") or {}).get(tool, {})}
    idx = [(i, values[c["name"]]) for i, c in enumerate(columns) if c["name"] in values]
    if not idx:
        return rows

    def one(v: Any, m: dict[str, str]) -> Any:
        if isinstance(v, list):
            return ", ".join(str(m.get(x, x)) for x in v)
        if isinstance(v, str) and "," in v:  # 코드 목록을 쉼표로 이은 값(예: orders.t)
            return ", ".join(m.get(x, x) for x in v.split(","))
        return m.get(v, v) if isinstance(v, str) else v

    out = [list(r) for r in rows]
    for row in out:
        for i, m in idx:
            row[i] = one(row[i], m)
    return out
