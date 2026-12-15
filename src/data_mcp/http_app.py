"""Streamable-HTTP entry point (stateless: a server restart never invalidates client sessions).

On loopback (the default) only local Host headers are accepted, so a web page cannot reach the server through
DNS rebinding. Listening on any other address needs DATA_MCP_TOKEN: every /mcp request must then carry it as a
bearer token — the server reads the production replica, so it never runs open on a network.
"""

from __future__ import annotations

import contextlib
import hmac
import logging
from collections.abc import AsyncIterator

import anyio
import uvicorn
from mcp.server.streamable_http_manager import StreamableHTTPSessionManager
from mcp.server.transport_security import TransportSecuritySettings
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, PlainTextResponse
from starlette.routing import Mount, Route
from starlette.types import Receive, Scope, Send

from data_mcp import executor
from data_mcp.config import settings
from data_mcp.db import close_all
from data_mcp.server import build_server, configure_logging
from data_mcp.tools import TOOLS

log = logging.getLogger("data_mcp")

LOOPBACK = ("127.0.0.1", "localhost", "::1")
_LOCAL_HOSTS = ("127.0.0.1", "localhost", "[::1]")  # as written in a Host header


def create_app(host: str = "127.0.0.1", token: str | None = None) -> Starlette:
    security = (TransportSecuritySettings(allowed_hosts=[*_LOCAL_HOSTS, *(f"{h}:*" for h in _LOCAL_HOSTS)])
                if host in LOOPBACK else TransportSecuritySettings(enable_dns_rebinding_protection=False))
    manager = StreamableHTTPSessionManager(app=build_server(), stateless=True, json_response=True,
                                           security_settings=security)
    expected = f"Bearer {token}".encode() if token else None

    async def mcp_endpoint(scope: Scope, receive: Receive, send: Send) -> None:
        if expected is not None:
            given = dict(scope.get("headers") or []).get(b"authorization", b"")
            if not hmac.compare_digest(given, expected):
                await PlainTextResponse("Unauthorized", status_code=401)(scope, receive, send)
                return
        await manager.handle_request(scope, receive, send)

    async def healthz(_: Request) -> JSONResponse:
        return JSONResponse({"status": "ok"})

    async def readyz(_: Request) -> JSONResponse:
        """Every database the tools read answers `SELECT 1` — for monitoring (healthz only says the process is up)."""
        dbs = sorted({t.query.dbname for t in TOOLS})
        down = [db for db, ok in zip(dbs, [await _answers(db) for db in dbs], strict=True) if not ok]
        return JSONResponse({"status": "down" if down else "ok", "down": down}, status_code=503 if down else 200)

    @contextlib.asynccontextmanager
    async def lifespan(_: Starlette) -> AsyncIterator[None]:
        async with manager.run():
            try:
                yield
            finally:
                close_all()

    return Starlette(
        routes=[Route("/healthz", healthz), Route("/readyz", readyz), Mount("/mcp", app=mcp_endpoint)],
        lifespan=lifespan,
    )


async def _answers(db: str) -> bool:
    try:
        with anyio.fail_after(10):
            await anyio.to_thread.run_sync(executor.ping, db)
        return True
    except Exception:
        log.warning("readyz: %s does not answer", db, exc_info=True)
        return False


def main() -> None:
    configure_logging()
    s = settings()
    if s.http_host not in LOOPBACK and not s.http_token:
        raise SystemExit(f"DATA_MCP_HTTP_HOST={s.http_host} 는 루프백이 아닙니다. DATA_MCP_TOKEN을 설정해야 시작합니다.")
    # log_config=None: uvicorn's own loggers go through the handler configure_logging set
    uvicorn.run(create_app(s.http_host, s.http_token), host=s.http_host, port=s.http_port, log_config=None)
