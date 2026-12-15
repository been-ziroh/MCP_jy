"""Korean labels of result columns, from column_labels.yaml (common labels + per-tool overrides). The server sends
each column with its label, so every client shows the same headers."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

_FILE = Path(__file__).with_name("column_labels.yaml")


@lru_cache(maxsize=1)
def _labels() -> tuple[dict[str, str], dict[str, dict[str, str]]]:
    data: dict[str, Any] = yaml.safe_load(_FILE.read_text(encoding="utf-8")) or {}
    return dict(data.get("common") or {}), {k: dict(v or {}) for k, v in (data.get("tools") or {}).items()}


def label(tool: str, column: str) -> str:
    """Korean header for a result column; the column name itself when no label is defined."""
    common, tools = _labels()
    return tools.get(tool, {}).get(column) or common.get(column) or column


def code_choices(column: str) -> str:
    """'NORMAL(일반배송) / TODAY(당일배송) / …' from the sheet policy's code → 화면 이름 table, so a tool description
    and the sheet read the same names."""
    from data_mcp.output.sheet_policy import value_names

    return " / ".join(f"{code}({name})" for code, name in value_names(column).items())
