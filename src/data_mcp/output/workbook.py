"""How a result becomes a sheet: the named columns in order, internal IDs and codes out (sheet_policy.yaml), code
values in Korean."""

from __future__ import annotations

from typing import Any

from data_mcp.output.sheet_policy import hide, is_hidden, map_values


def ids_only(tool: str, wanted: list[str] | None) -> bool:
    """A named column list that is IDs only: the sheet would be empty."""
    return bool(wanted) and all(is_hidden(tool, c) for c in wanted or [])


def shape(tool: str, columns: list[dict[str, Any]], rows: list[list[Any]],
          wanted: list[str] | None) -> tuple[list[dict[str, Any]], list[list[Any]]]:
    # A named column list picks and orders the columns; internal IDs and codes stay out either way.
    if wanted:
        columns, rows = _select_columns(columns, rows, wanted)
    columns, rows = hide(tool, columns, rows)
    rows = map_values(tool, columns, rows)
    return [{**c, "label": c.get("label") or c["name"]} for c in columns], rows


def _select_columns(columns: list[dict[str, Any]], rows: list[list[Any]],
                    wanted: list[str]) -> tuple[list[dict[str, Any]], list[list[Any]]]:
    names = [c["name"] for c in columns]
    idx = [names.index(w) for w in dict.fromkeys(wanted) if w in names]
    return [columns[i] for i in idx], [[row[i] for i in idx] for row in rows]
