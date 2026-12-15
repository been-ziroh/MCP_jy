"""조회 조건 문구 from a result's `applied` (the conditions the server ran with: labels, values, defaults and tab)."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

# (param key, its values) → display text, or None for the plain values
Namer = Callable[[str, list[Any]], str | None]


def describe(applied: list[dict[str, Any]] | None, namer: Namer | None = None) -> str:
    parts = []
    for c in applied or []:
        key, label, value = c["key"], c["label"], c["value"]
        if key == "group_by":
            parts.append(f"{label} " + " × ".join(value) if value else "전체 1행")
        elif c.get("period"):
            parts.append(f"{label} {value[0] or ''} ~ {value[1] or ''}".strip())
        else:
            parts.append(f"{label} {_value(key, value, namer)}")
    return " · ".join(parts) or "(조건 없음)"


def _value(key: str, value: Any, namer: Namer | None) -> str:
    if value is None:
        return "무관"
    if isinstance(value, bool):
        return "예" if value else "아니오"
    values = value if isinstance(value, list) else [value]
    return (namer and namer(key, values)) or ", ".join(str(v) for v in values)


def named(values: list[Any], names: dict[Any, str]) -> str:
    """'이름(ID)' for the IDs with a known name, the bare ID otherwise."""
    return ", ".join(f"{names[v]}({v})" if v in names else str(v) for v in values)

