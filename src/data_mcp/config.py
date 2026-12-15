"""Runtime settings, read from the environment (optionally a dotenv file)."""

from __future__ import annotations

import os
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from dotenv import load_dotenv


@dataclass(frozen=True)
class Settings:
    db_host: str
    db_port: int
    db_user: str
    db_password: str
    statement_timeout_ms: int
    max_rows: int
    pool_max_size: int
    pool_timeout_s: float
    http_host: str
    http_port: int
    http_token: str | None   # required when the HTTP server listens beyond loopback


@lru_cache(maxsize=1)
def settings() -> Settings:
    # First wins: process environment > ./.env > ~/.env (or DATA_MCP_ENV_FILE).
    fallback = os.environ.get("DATA_MCP_ENV_FILE", str(Path.home() / ".env"))
    for env_file in (Path.cwd() / ".env", Path(fallback)):
        if env_file.is_file():
            load_dotenv(env_file, override=False)

    def req(name: str) -> str:
        value = os.environ.get(name)
        if not value:
            raise RuntimeError(f"missing required environment variable {name}")
        return value

    return Settings(
        db_host=req("DATA_MCP_DB_HOST"),
        db_port=int(os.environ.get("DATA_MCP_DB_PORT", "5432")),
        db_user=req("DATA_MCP_DB_USER"),
        db_password=req("DATA_MCP_DB_PASSWORD"),
        statement_timeout_ms=int(os.environ.get("DATA_MCP_STATEMENT_TIMEOUT_MS", "120000")),
        max_rows=int(os.environ.get("DATA_MCP_MAX_ROWS", "200000")),
        pool_max_size=int(os.environ.get("DATA_MCP_POOL_MAX_SIZE", "2")),
        pool_timeout_s=float(os.environ.get("DATA_MCP_POOL_TIMEOUT_S", "10")),
        http_host=os.environ.get("DATA_MCP_HTTP_HOST", "127.0.0.1"),
        http_port=int(os.environ.get("DATA_MCP_HTTP_PORT", "8010")),
        http_token=os.environ.get("DATA_MCP_TOKEN") or None,
    )
