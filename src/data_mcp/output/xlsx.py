"""Deterministic XLSX writer: one sheet per result (split past Excel's row limit) + a 조건 sheet."""

from __future__ import annotations

import io
import json
import re
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any
from zoneinfo import ZoneInfo

from openpyxl import Workbook
from openpyxl.cell import WriteOnlyCell
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from openpyxl.worksheet._write_only import WriteOnlyWorksheet

KST = ZoneInfo("Asia/Seoul")
EXCEL_MAX_DATA_ROWS = 1_048_575  # 1,048,576 rows minus the header
_SHEET_BAD_CHARS = re.compile(r"[\[\]:*?/\\]")


@dataclass
class Sheet:
    title: str
    columns: list[dict[str, str]]  # [{name, pg_type}]
    rows: list[list[Any]]


@dataclass
class Book:
    sheets: list[Sheet]
    conditions: list[tuple[str, str]] = field(default_factory=list)


def to_xlsx(book: Book, *, max_rows_per_sheet: int = EXCEL_MAX_DATA_ROWS) -> bytes:
    wb = Workbook(write_only=True)
    used: set[str] = set()
    for sheet in book.sheets:
        chunks = [sheet.rows[i:i + max_rows_per_sheet] for i in range(0, len(sheet.rows), max_rows_per_sheet)] or [[]]
        for n, chunk in enumerate(chunks, start=1):
            title = sheet.title if len(chunks) == 1 else f"{sheet.title} ({n})"
            ws = wb.create_sheet(_unique_title(title, used))
            ws.append([c.get("label") or c["name"] for c in sheet.columns])
            types = [c.get("pg_type", "") for c in sheet.columns]
            for row in chunk:
                ws.append([_safe_cell(ws, cell_value(v, t)) for v, t in zip(row, types)])
    if book.conditions:
        ws = wb.create_sheet(_unique_title("조건", used))
        ws.append(["항목", "값"])
        for k, v in book.conditions:
            ws.append([_safe_cell(ws, k), _safe_cell(ws, v)])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def cell_value(value: Any, pg_type: str) -> Any:
    """Convert a JSON value from the MCP result into an Excel-friendly cell."""
    if value is None:
        return None
    if pg_type.endswith("[]") or isinstance(value, list):
        return ", ".join("" if v is None else str(v) for v in value) if isinstance(value, list) else str(value)
    if pg_type in ("json", "jsonb") or isinstance(value, dict):
        return json.dumps(value, ensure_ascii=False)
    if pg_type == "timestamptz" and isinstance(value, str):
        # openpyxl rejects tz-aware datetimes: show KST wall-clock time.
        return datetime.fromisoformat(value).astimezone(KST).replace(tzinfo=None)
    if pg_type == "timestamp" and isinstance(value, str):
        return datetime.fromisoformat(value)
    if pg_type == "date" and isinstance(value, str):
        return date.fromisoformat(value)
    if pg_type == "numeric" and isinstance(value, str):
        try:
            d = Decimal(value)
        except InvalidOperation:
            return value
        return int(d) if d == d.to_integral_value() else float(d)
    return value


def _safe_cell(ws: WriteOnlyWorksheet, value: Any) -> Any:
    """DB text starting with '=' would be stored as a formula and run in Excel: force it to plain text. Control
    characters (free-text DB fields) are not allowed in a cell and would fail the whole workbook: drop them."""
    if not isinstance(value, str):
        return value
    value = ILLEGAL_CHARACTERS_RE.sub("", value)
    if value.startswith("="):
        cell = WriteOnlyCell(ws, value=value)
        cell.data_type = "s"
        return cell
    return value


def _unique_title(title: str, used: set[str]) -> str:
    base = _SHEET_BAD_CHARS.sub("_", title).strip() or "Sheet"
    base = base[:31]
    candidate, n = base, 2
    while candidate in used:
        suffix = f"~{n}"
        candidate = base[:31 - len(suffix)] + suffix
        n += 1
    used.add(candidate)
    return candidate


def safe_filename(title: str) -> str:
    return re.sub(r"[^\w가-힣\-]+", "_", title).strip("_")[:60] or "data"
