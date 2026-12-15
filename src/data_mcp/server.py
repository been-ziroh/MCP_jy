"""MCP server (low-level SDK): tools = registered fixed queries, resource = domain guide."""

from __future__ import annotations

import base64
import contextlib
import hashlib
import importlib.metadata
import json
import logging
import os
import re
import sys
import time
from pathlib import Path
from typing import Any

import anyio
from mcp import types
from mcp.server.lowlevel import Server
from pydantic import ValidationError

from data_mcp import executor, export
from data_mcp.config import settings
from data_mcp.domains import DOMAINS
from data_mcp.errors import DataMcpError, ErrorCode
from data_mcp.labels import label
from data_mcp.registry import Period, ToolSpec
from data_mcp.tools import (
    RESOURCES,
    RESOURCES_BY_URI,
    TOOLS,
    TOOLS_BY_NAME,
)

log = logging.getLogger("data_mcp")

PREVIEW_ROWS = 20   # rows of a list shown to the model; every row is in the result's file
INLINE_ROWS = 500   # counts and sums longer than this are shown as a preview too (lookups always whole: their IDs go on)
# Workbook folder: set only by the stdio transport (a person's own client) — build_excel also saves there. The HTTP
# server never writes files.
EXPORT_DIR: Path | None = None
# Sent at initialize: how to use these tools, for any MCP client (clients show it to their model).
INSTRUCTIONS = (Path(__file__).with_name("instructions.md")).read_text(encoding="utf-8").strip()

# What every tool's structuredContent holds on success (an error result holds {"error": {code, message}} and sets
# isError, which clients do not check against this schema).
OUTPUT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "columns": {"type": "array", "items": {"type": "object", "properties": {
            "name": {"type": "string"}, "pg_type": {"type": "string"}, "label": {"type": "string"}}}},
        "rows": {"type": "array", "items": {"type": "array"}},
        "row_count": {"type": "integer"},
        "elapsed_ms": {"type": "integer"},
        "kind": {"type": "string", "enum": ["data", "lookup", "aggregate"]},
        "applied": {"type": "array", "items": {"type": "object"}},
        "preview": {"type": "boolean"},
        "file": {"type": "string"},
        "path": {"type": "string"},
        "file_error": {"type": "string"},
        "note": {"type": "string"},
        "conditions": {"type": "string"},
    },
    "required": ["columns", "rows", "row_count", "kind", "applied"],
}
# Every tool only reads the replica through a fixed query: no side effects, same call = same effect, no outside world.
READ_ONLY = types.ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False)

CANCEL_WAIT_S = 30  # how long a cancelled call waits for its statement to stop before giving up its slot anyway
# One call may run several statements (ID check, steps, the query, name lookups) and wait for a slot first. Over
# stateless HTTP a client that gives up cannot cancel it, so the server stops the call itself — before the agent's
# 140 s call timeout, so its slot is free when the agent tries again.
CALL_DEADLINE_S = float(os.environ.get("DATA_MCP_CALL_DEADLINE_S", "130"))

_db_limiters: dict[str, anyio.CapacityLimiter] = {}


def _limiter(dbname: str) -> anyio.CapacityLimiter:
    # At most pool_max_size worker threads wait on one database's pool at a time.
    if dbname not in _db_limiters:
        _db_limiters[dbname] = anyio.CapacityLimiter(settings().pool_max_size)
    return _db_limiters[dbname]


async def _run(query: Any, params: Any) -> executor.QueryResult:
    """Run a query in a worker thread holding a slot on every database it touches — its steps may read another one —
    taken in name order, so two calls never hold one each and wait on the other. Without the step's slot, a step
    could wait on a pool already busy with other calls and time out.

    A cancelled call (the client sent notifications/cancelled) cancels the statement on the database and waits for
    the thread to give its connection back, so the slot is free when this returns."""
    async with contextlib.AsyncExitStack() as stack:
        for db in sorted({query.dbname, *(st.dbname for st in query.steps)}):
            await stack.enter_async_context(_limiter(db))
        cancel = executor.Cancel()
        try:
            return await anyio.to_thread.run_sync(lambda: executor.run(query, params, cancel=cancel),
                                                  abandon_on_cancel=True)
        except anyio.get_cancelled_exc_class():
            cancel.cancel()
            with anyio.CancelScope(shield=True):   # the slot is released only once the connection is back
                await anyio.to_thread.run_sync(cancel.finished.wait, CANCEL_WAIT_S)
            raise


def build_server() -> Server:
    server: Server = Server("data-mcp", version=importlib.metadata.version("data-mcp"), instructions=INSTRUCTIONS)

    @server.list_tools()
    async def list_tools() -> list[types.Tool]:
        return [
            types.Tool(name=t.name, title=t.screen, description=t.full_description(), inputSchema=_schema(t),
                       outputSchema=OUTPUT_SCHEMA, annotations=READ_ONLY, _meta={"kind": t.kind, "domain": t.domain})
            for t in TOOLS
        ]

    # Input is validated by the Pydantic params model (extra="forbid"), not the SDK's jsonschema pass,
    # so every failure maps to the same VALIDATION result shape.
    @server.call_tool(validate_input=False)
    async def call_tool(name: str, arguments: dict[str, Any]) -> types.CallToolResult:
        return await handle_call(name, arguments)

    @server.list_resources()
    async def list_resources() -> list[types.Resource]:
        return [
            types.Resource(uri=r.uri, name=r.name, description=r.description, mimeType="application/json")
            for r in RESOURCES
        ]

    @server.read_resource()
    async def read_resource(uri: Any) -> str:
        spec = RESOURCES_BY_URI.get(str(uri))
        if spec is None:
            raise ValueError("unknown resource")
        return json.dumps(DOMAINS, ensure_ascii=False)

    return server


async def handle_call(name: str, arguments: dict[str, Any]) -> types.CallToolResult:
    started = time.monotonic()
    spec = TOOLS_BY_NAME.get(name)
    entry: dict[str, Any] = {"event": "tool_call", "tool": name, "params": arguments,
                             "params_hash": _hash(arguments)}
    period = params = None
    try:
        with anyio.fail_after(CALL_DEADLINE_S):
            if spec is None:
                raise DataMcpError(ErrorCode.UNKNOWN_TOOL)
            arguments = dict(arguments)
            wanted, title = (arguments.pop("columns", None), arguments.pop("file_title", None)) \
                if spec.kind != "lookup" else (None, None)
            params = _validate(spec, arguments)
            period = params.date_range()
            if period is not None and period.too_long():
                raise DataMcpError(ErrorCode.PERIOD_TOO_LONG, _too_long_message(period))
            entry["db"] = spec.query.dbname
            sent = time.monotonic()
            result = await _run(spec.query, params)
            # Where the time went: the query itself (steps included) and the wait for a database slot before it.
            run_ms = int((time.monotonic() - sent) * 1000)
            entry.update(code="OK", row_count=result.row_count, db_ms=result.elapsed_ms,
                         queue_ms=max(run_ms - result.elapsed_ms, 0))
            columns = [{**c, "label": label(name, c["name"])} for c in result.columns]
            kind, applied = spec.kind_for(params), params.applied()
            text = f"{name}: {result.row_count}행, 컬럼 {len(result.columns)}개"
            shown: dict[str, Any] = {}
            content: list[Any] = []
            if kind != "lookup" and result.rows:  # the rows as a workbook, in this result (lookups only pass IDs on)
                building = time.monotonic()
                try:
                    out = export.Result(name, arguments, applied, columns, result.rows)
                    built = await anyio.to_thread.run_sync(
                        export.build, out, wanted, title or _file_title(spec.screen))
                except DataMcpError:
                    raise  # a column choice to fix: the caller picks again
                except Exception:
                    log.exception("building the workbook failed")
                    shown["file_error"] = "엑셀 파일을 만들지 못했습니다(서버 로그 참조)"
                    text += f" — {shown['file_error']}"
                else:
                    entry.update(file_ms=int((time.monotonic() - building) * 1000), file_bytes=len(built.data))
                    content.append(types.EmbeddedResource(type="resource", resource=types.BlobResourceContents(
                        uri=f"file:///{built.filename}", mimeType=export.XLSX, blob=base64.b64encode(built.data).decode())))
                    shown["file"] = built.filename
                    shown["conditions"] = built.conditions
                    text += f" — 파일 {built.filename}"
                    if EXPORT_DIR:
                        shown.update(await _save(built))
                        text += f" ({shown.get('path') or shown['file_error']})"
            if kind != "lookup" and "conditions" not in shown and "file_error" not in shown:
                # No rows, so no workbook: the 조회 조건 in words all the same.
                shown["conditions"] = export.conditions(export.Result(name, arguments, applied, columns, result.rows))
            # The model reads a look at a list (the file has every row); counts, sums and lookups come whole — it answers
            # from them and passes their IDs on — unless they are too long to read.
            if kind != "lookup" and result.row_count > (PREVIEW_ROWS if kind == "data" else INLINE_ROWS):
                text += f" — 앞 {PREVIEW_ROWS}행만 미리보기"
                shown.update(rows=result.rows[:PREVIEW_ROWS], preview=True)
            entry["file"] = shown.get("file")
            structured = {**result.to_structured(), "columns": columns, **shown, "kind": kind, "applied": applied,
                          **({"note": note} if (note := (spec.result_note(params, result) if spec.result_note
                                                          else spec.filter_note(params, result))) else {})}
            return types.CallToolResult(
                # A one-line summary, then the structured part as JSON text too (as the MCP spec asks, for clients that
                # show their model only text content), then the file as a resource.
                content=[types.TextContent(type="text", text=text),
                         types.TextContent(type="text", text=json.dumps(structured, ensure_ascii=False, default=str)),
                         *content],
                structuredContent=structured,
                isError=False,
            )
    except TimeoutError:  # the whole call (its queries, the wait for a slot, the workbook) ran past the deadline
        entry.update(code=str(ErrorCode.DB_TIMEOUT), error_detail=f"call deadline {CALL_DEADLINE_S}s")
        if spec is not None and params is not None:
            return _error_result(ErrorCode.DB_TIMEOUT, _timeout_message(spec, params, period))
        return _error_result(ErrorCode.DB_TIMEOUT, DataMcpError(ErrorCode.DB_TIMEOUT).safe_message)
    except DataMcpError as e:
        entry.update(code=str(e.code), error_detail=_detail(e))
        if e.code == ErrorCode.DB_TIMEOUT and spec is not None and params is not None:
            return _error_result(e.code, _timeout_message(spec, params, period))
        return _error_result(e.code, e.safe_message)
    except Exception as e:  # noqa: BLE001 — anything unexpected stays in the server log only
        entry.update(code=str(ErrorCode.INTERNAL), error_detail=repr(e))
        err = DataMcpError(ErrorCode.INTERNAL)
        return _error_result(err.code, err.safe_message)
    finally:
        entry["elapsed_ms"] = int((time.monotonic() - started) * 1000)
        log.info(json.dumps(entry, ensure_ascii=False, default=str))


def _schema(t: ToolSpec) -> dict[str, Any]:
    """The tool's params, plus the file's own arguments (columns, file_title) for every tool that returns a file."""
    schema = _slim(t.input_schema())
    if t.kind != "lookup":
        schema["properties"] = {**schema.get("properties", {}), **export.FILE_ARGS}
    return schema


def _file_title(screen: str) -> str:
    """The workbook's default title: the screen's own name ('주문 > 주문 · 주문 > 수기 주문 — 목록·건수' → '주문'), without the
    notes after it."""
    first = re.split(r" — | · | \+ |\(", screen)[0]
    return first.split(">")[-1].strip()


def _slim(node: Any) -> Any:
    """Pydantic's schema without what the model never needs: titles, the 'or null' branch of an optional field and its
    null default (a field left out is already optional). The server still validates against the full model."""
    if isinstance(node, list):
        return [_slim(n) for n in node]
    if not isinstance(node, dict):
        return node
    node = {k: _slim(v) for k, v in node.items() if not (k == "title" and isinstance(v, str))}
    alts = node.get("anyOf")
    if isinstance(alts, list) and {"type": "null"} in alts:
        alts = [a for a in alts if a != {"type": "null"}]
        rest = {k: v for k, v in node.items() if k != "anyOf"}
        node = {**alts[0], **rest} if len(alts) == 1 else {**rest, "anyOf": alts}
    if "default" in node and node["default"] is None:
        del node["default"]
    return node


async def _save(built: export.Built) -> dict[str, str]:
    """stdio: the file also lands in the export folder; a folder or disk problem is the user's to fix, so its reason
    is said (the file is still in the result)."""
    assert EXPORT_DIR is not None
    try:
        return {"path": str(await anyio.to_thread.run_sync(export.save, built.data, built.filename, EXPORT_DIR))}
    except OSError as e:
        log.exception("saving the workbook failed")
        return {"file_error": f"엑셀 파일을 {EXPORT_DIR}에 저장하지 못했습니다: {e.strerror or type(e).__name__}"}


def _validate(spec: ToolSpec, arguments: dict[str, Any]):
    try:
        return spec.query.params_model.model_validate(arguments)
    except ValidationError as e:
        # Field paths and messages only — never echo the submitted values.
        problems = "; ".join(
            f"{'.'.join(str(p) for p in err['loc']) or '(root)'}: {_message(err, spec, arguments)}" for err in e.errors()
        )
        raise DataMcpError(ErrorCode.VALIDATION, f"파라미터가 올바르지 않습니다 — {problems}") from e


def _message(err: Any, spec: ToolSpec, arguments: dict[str, Any]) -> str:
    """Pydantic's message, made actionable where it can be: an impossible calendar date, or a parameter this tool
    does not take (named with the tools that do, so the condition moves there instead of being dropped)."""
    if err["type"].startswith("date") and "day value is outside expected range" in err["msg"]:
        return "없는 날짜입니다(그 달의 날 수를 넘음 — 2월은 28일, 윤년만 29일). 그 달의 마지막 날로 고쳐 다시 호출하세요"
    if err["type"] == "extra_forbidden" and err["loc"]:
        takers = _takers(str(err["loc"][-1]), spec, arguments)
        if takers:
            return f"{spec.name}에 없는 조건입니다. 이 조건을 받는 툴: {', '.join(takers)}"
    return err["msg"]


def _takers(param: str, spec: ToolSpec, arguments: dict[str, Any]) -> list[str]:
    """Other tools that take `param`; with a period in the call, those that also take a period (a quantity over a
    period is not a current-stock view)."""
    def fields(t: ToolSpec) -> set[str]:
        return set(t.query.params_model.model_fields)

    takers = [t for t in TOOLS if t is not spec and param in fields(t)]
    if any(k.endswith("_from") for k in arguments):
        takers = [t for t in takers if any(f.endswith("_from") for f in fields(t))] or takers
    return [t.name for t in takers][:5]


def _timeout_message(spec: ToolSpec, params: Any, period: Period | None) -> str:
    """What the call ran over, and what would narrow it — so the user is asked something answerable."""
    fields = spec.query.params_model.model_fields
    narrow = []
    if "customer_ids" in fields and not getattr(params, "customer_ids", None):
        narrow.append("고객사 지정(지금은 고객사 없이 조회)")
    if period is not None:
        narrow.append(f"기간 줄이기(지금 {(period.end - period.start).days + 1}일)")
    return ("쿼리가 제한 시간 안에 끝나지 않았습니다. 사용자에게 범위를 좁혀 달라고 묻는다"
            + (f" — 좁힐 수 있는 것: {', '.join(narrow)}" if narrow else "") + ".")


def _too_long_message(p: Period) -> str:
    days = (p.end - p.start).days + 1
    return f"이 툴은 한 번에 최대 {p.max_days}일까지 조회합니다(요청 {days}일). 사용자에게 기간을 좁혀 달라고 묻는다"


def _error_result(code: ErrorCode, message: str) -> types.CallToolResult:
    error: dict[str, Any] = {"code": str(code), "message": message}
    return types.CallToolResult(
        content=[types.TextContent(type="text", text=f"{code}: {message}")],
        structuredContent={"error": error},
        isError=True,
    )


def _detail(e: DataMcpError) -> str | None:
    return repr(e.__cause__) if e.__cause__ is not None else None


def _hash(arguments: dict[str, Any]) -> str:
    raw = json.dumps(arguments, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(raw.encode()).hexdigest()[:16]


def configure_logging() -> None:
    # Logs go to stderr (stdout belongs to the stdio transport); in Docker that is `docker compose logs`.
    logging.basicConfig(handlers=[logging.StreamHandler(sys.stderr)], level=logging.INFO,
                        format="%(asctime)s %(name)s %(message)s", force=True)


def main_stdio() -> None:
    """Local transport: a person's own client (Claude Code, Claude Desktop). Results are also written as workbooks
    to DATA_MCP_EXPORT_DIR (default ~/Downloads/data-mcp). Production uses data_mcp.http_app."""
    from mcp.server.stdio import stdio_server

    global EXPORT_DIR
    EXPORT_DIR = Path(os.environ.get("DATA_MCP_EXPORT_DIR") or Path.home() / "Downloads" / "data-mcp").expanduser()
    configure_logging()
    server = build_server()

    async def _run() -> None:
        async with stdio_server() as (read, write):
            await server.run(read, write, server.create_initialization_options())

    anyio.run(_run)
