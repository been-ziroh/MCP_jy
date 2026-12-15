"""One small, lazily created connection pool per replica database."""

from __future__ import annotations

import threading

from psycopg_pool import ConnectionPool

from data_mcp.config import settings

_pools: dict[str, ConnectionPool] = {}
_lock = threading.Lock()


def get_pool(dbname: str) -> ConnectionPool:
    pool = _pools.get(dbname)
    if pool is not None:
        return pool
    with _lock:
        pool = _pools.get(dbname)
        if pool is None:
            s = settings()
            pool = ConnectionPool(
                conninfo="",
                kwargs={
                    "host": s.db_host,
                    "port": s.db_port,
                    "user": s.db_user,
                    "password": s.db_password,
                    "dbname": dbname,
                    "connect_timeout": 10,
                    # Defense 1: every session is read-only with a statement timeout.
                    "options": (
                        "-c default_transaction_read_only=on "
                        f"-c statement_timeout={s.statement_timeout_ms}"
                    ),
                    "application_name": "data-mcp",
                },
                min_size=0,
                max_size=s.pool_max_size,
                timeout=s.pool_timeout_s,
                # A connection dropped while idle (network down, replica restart) is replaced, not handed out.
                check=ConnectionPool.check_connection,
                open=True,
            )
            _pools[dbname] = pool
    return pool


def close_all() -> None:
    with _lock:
        for pool in _pools.values():
            pool.close()
        _pools.clear()
