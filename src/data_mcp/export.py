"""A data call's rows as a workbook, returned in the call's own result (one result = one file): internal IDs out,
Korean code values and a 조회 조건 sheet (data_mcp.output). On stdio the file is also saved to the export folder (the
client is a person's own app)."""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

import anyio

from data_mcp.errors import DataMcpError, ErrorCode
from data_mcp.output.conditions import describe
from data_mcp.output.sheet_policy import is_hidden
from data_mcp.output.workbook import ids_only, shape
from data_mcp.output.xlsx import KST, Book, Sheet, safe_filename, to_xlsx

log = logging.getLogger("data_mcp.export")

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
# The arguments every data tool takes besides its own params: they shape the file, not the query.
FILE_ARGS: dict[str, Any] = {
    "columns": {"type": "array", "items": {"type": "string"}, "minItems": 1,
                "description": "엑셀에 넣을 칸 이름(결과 columns의 name, 원하는 순서대로). 요청에 출력 칸이 지정됐을 때만 — "
                               "비우면 전체 칸. 내부 ID 칸은 넣지 않는다"},
    "file_title": {"type": "string", "description": "엑셀 파일 제목(한국어, 확장자 제외)"},
}


@dataclass(frozen=True)
class Result:
    tool: str
    args: dict[str, Any]
    applied: list[dict[str, Any]]
    columns: list[dict[str, Any]]
    rows: list[list[Any]]
    read_at: datetime = field(default_factory=lambda: datetime.now(KST))


@dataclass
class Built:
    data: bytes
    filename: str
    rows: int
    conditions: str


def build(result: Result, wanted: list[str] | None, title: str | None) -> Built:
    """The result as a workbook. A column list naming columns the result lacks, or IDs only, is refused
    (VALIDATION) — the caller picks again."""
    names = [c["name"] for c in result.columns]
    if unknown := [c for c in wanted or [] if c not in names]:
        raise DataMcpError(ErrorCode.VALIDATION, f"없는 칸: {unknown}. 쓸 수 있는 칸: {names}")
    if ids_only(result.tool, wanted):
        shown = [c for c in names if not is_hidden(result.tool, c)]
        raise DataMcpError(ErrorCode.VALIDATION, f"요청한 칸 {wanted}이 모두 내부 ID입니다 — ID는 엑셀에 넣지 않습니다. "
                                                 f"쓸 수 있는 칸: {shown}")
    cond = conditions(result)
    columns, rows = shape(result.tool, result.columns, result.rows, wanted)
    now = datetime.now(KST)
    book = Book([Sheet(title or result.tool, columns, rows)], [
        ("조회 조건", cond),
        ("조회", f"{result.tool} {json.dumps(result.args, ensure_ascii=False)}"),
        ("조회 시각(KST)", result.read_at.strftime("%Y-%m-%d %H:%M")),
        ("행 수", f"{len(rows):,}"),
        ("칸", ", ".join(f"{c['label']}({c['name']})" for c in columns)),
    ])
    return Built(to_xlsx(book), f"{safe_filename(title or result.tool)}_{now.strftime('%Y%m%d_%H%M')}.xlsx",
                 len(rows), cond)


def conditions(result: Result) -> str:
    """The 조회 조건 in words."""
    return describe(result.applied)


def save(data: bytes, filename: str, folder: Path) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    stem = filename.removesuffix(".xlsx")
    n = 1
    while True:  # parallel calls in the same minute each get their own file
        path = folder / (f"{stem}.xlsx" if n == 1 else f"{stem}_{n}.xlsx")
        try:
            f = path.open("xb")
        except FileExistsError:
            n += 1
            continue
        try:
            with f:
                f.write(data)
        except BaseException:  # no half-written workbook left behind (disk full, also when closing flushes)
            path.unlink(missing_ok=True)
            raise
        return path

