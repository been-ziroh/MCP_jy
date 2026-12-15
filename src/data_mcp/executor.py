"""The single place that sends SQL to the database.

Only these statements are ever executed:
  - SET_READ_ONLY_SQL, SET_TIMEOUT_SQL      (module constants)
  - spec.sql, step.sql                       (registered .sql files; steps run first, in order)
  - a fact tool's SQL                        (assembled by data_mcp.facts from its registered base.sql and declared
                                              axis fragments, for the call's validated axes — spec.sql_for)
  - EXPLAIN_PREFIX + any of the above        (explain mode — steps are not run, their list binds are empty)
Every transaction is rolled back; nothing is ever committed.
"""

from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass
from datetime import date, datetime
from datetime import time as dtime
from decimal import Decimal
from typing import Any, Literal

import psycopg
from psycopg_pool import PoolTimeout

from data_mcp.config import settings
from data_mcp.db import get_pool
from data_mcp.errors import DataMcpError, ErrorCode
from data_mcp.registry import ROW_LIMIT_KEY, Params, QuerySpec, Step

SET_READ_ONLY_SQL = "SET TRANSACTION READ ONLY"
SET_TIMEOUT_SQL = "SELECT set_config('statement_timeout', %(t)s::text, true)"
EXPLAIN_PREFIX = "EXPLAIN (FORMAT JSON) "

log = logging.getLogger("data_mcp.executor")


@dataclass(frozen=True)
class QueryResult:
    columns: list[dict[str, str]]
    rows: list[list[Any]]
    row_count: int
    elapsed_ms: int

    def to_structured(self) -> dict[str, Any]:
        return {
            "columns": self.columns,
            "rows": self.rows,
            "row_count": self.row_count,
            "elapsed_ms": self.elapsed_ms,
        }


class Cancel:
    """Lets the caller stop a run from another thread: the running statement is cancelled on the server (a client
    that gave up should not keep a pool slot for up to the statement timeout), and no later step starts."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._conn: psycopg.Connection | None = None
        self.cancelled = False
        self.finished = threading.Event()   # set when the run is over and its connection is back in the pool

    def cancel(self) -> None:
        with self._lock:
            self.cancelled = True
            if self._conn is not None:
                self._conn.cancel_safe()

    def _attach(self, conn: psycopg.Connection | None) -> None:
        with self._lock:
            if conn is not None and self.cancelled:
                raise DataMcpError(ErrorCode.CANCELLED)
            self._conn = conn


PING_SQL = "SELECT 1"  # readiness only — no table, no data


def ping(dbname: str) -> None:
    """`SELECT 1` on one database (readiness): raises when it does not answer."""
    with get_pool(dbname).connection(timeout=5) as conn:
        conn.execute(PING_SQL)


def run(spec: QuerySpec, params: Params, *, mode: Literal["data", "explain"] = "data",
        max_rows: int | None = None, cancel: Cancel | None = None) -> QueryResult:
    try:
        return _run(spec, params, mode, max_rows, cancel)
    finally:
        if cancel is not None:
            cancel.finished.set()


def _run(spec: QuerySpec, params: Params, mode: Literal["data", "explain"], max_rows: int | None,
         cancel: Cancel | None) -> QueryResult:
    s = settings()
    limit = s.max_rows if max_rows is None else max_rows
    binds = params.to_bind()
    if ROW_LIMIT_KEY in binds:
        raise DataMcpError(ErrorCode.INTERNAL)
    binds[ROW_LIMIT_KEY] = limit + 1

    started = time.monotonic()
    for st in spec.steps:
        if (st.when and binds.get(st.when) is None) or (st.unless and binds.get(st.unless) is not None):
            binds[st.out] = None
            continue
        if mode == "explain":
            binds[st.out] = []
            continue
        _, step_rows = _execute(st, st.sql, binds, s.statement_timeout_ms, cancel=cancel)
        if len(step_rows) > limit:
            raise DataMcpError(ErrorCode.RESULT_TOO_LARGE)
        binds[st.out] = [row[0] for row in step_rows]
    columns, rows = _execute(spec, spec.sql_for(params), binds, s.statement_timeout_ms, explain=mode == "explain",
                             cancel=cancel)

    if mode == "data" and len(rows) > limit:
        raise DataMcpError(ErrorCode.RESULT_TOO_LARGE)

    return QueryResult(
        columns=columns,
        rows=[[_jsonable(v) for v in row] for row in rows],
        row_count=len(rows),
        elapsed_ms=int((time.monotonic() - started) * 1000),
    )


def _execute(spec: QuerySpec | Step, sql: str, binds: dict[str, Any], timeout_ms: int,
             explain: bool = False, cancel: Cancel | None = None) -> tuple[list[dict[str, str]], list[Any]]:
    """Run one registered query (a tool's query or one of its steps) in a read-only, rolled-back transaction."""
    pool = get_pool(spec.dbname)
    try:
        conn = pool.getconn()
    except (PoolTimeout, psycopg.OperationalError) as e:
        raise DataMcpError(ErrorCode.DB_UNAVAILABLE) from e

    try:
        if cancel is not None:
            cancel._attach(conn)
        with conn.cursor() as cur:
            # Defense 2: the transaction itself is read-only (must be its first statement).
            cur.execute(SET_READ_ONLY_SQL)
            cur.execute(SET_TIMEOUT_SQL, {"t": str(timeout_ms)})
            if explain:
                cur.execute(EXPLAIN_PREFIX + sql, binds)
            else:
                cur.execute(sql, binds)
            rows = cur.fetchall()
            columns = [
                {"name": d.name, "pg_type": _type_name(conn, d.type_code)}
                for d in (cur.description or [])
            ]
    except psycopg.errors.QueryCanceled as e:
        raise DataMcpError(ErrorCode.CANCELLED if cancel is not None and cancel.cancelled else ErrorCode.DB_TIMEOUT) from e
    except psycopg.OperationalError as e:
        raise DataMcpError(ErrorCode.DB_UNAVAILABLE) from e
    finally:
        # Defense 3: never commit. Roll back before the connection goes back to the pool.
        # A dropped connection fails the rollback too; that must not replace the error above (the pool
        # discards a broken connection on putconn).
        try:
            conn.rollback()
        except psycopg.Error:
            log.warning("rollback failed; connection returned for the pool to discard")
        finally:
            if cancel is not None:
                cancel._attach(None)
            pool.putconn(conn)
    return columns, rows


def _type_name(conn: psycopg.Connection, oid: int) -> str:
    info = conn.adapters.types.get(oid)
    if info is None:
        return str(oid)
    return f"{info.name}[]" if oid == info.array_oid else info.name


def _jsonable(value: Any) -> Any:
    if isinstance(value, (datetime, date, dtime)):
        return value.isoformat()
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, (list, tuple)):
        return [_jsonable(v) for v in value]
    if isinstance(value, dict):
        return {k: _jsonable(v) for k, v in value.items()}
    if isinstance(value, (bytes, memoryview)):
        return None
    return value
