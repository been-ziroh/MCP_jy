"""Streamable-HTTP entry point (stateless: a server restart never invalidates client sessions).

On loopback (the default) only local Host headers are accepted, so a web page cannot reach the server through
DNS rebinding. Listening on any other address needs DATA_MCP_TOKEN: every /mcp request must then carry it as a
bearer token — the server reads the production replica, so it never runs open on a network.
"""

from __future__ import annotations

import contextlib
import hmac
import json
import logging
import math
import os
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

from data_mcp import executor, ratelimit
from data_mcp.config import settings
from data_mcp.db import close_all
from data_mcp.server import build_server, configure_logging
from data_mcp.tools import TOOLS

log = logging.getLogger("data_mcp")

LOOPBACK = ("127.0.0.1", "localhost", "::1")
_LOCAL_HOSTS = ("127.0.0.1", "localhost", "[::1]")  # as written in a Host header


def create_app(host: str = "127.0.0.1", token: str | None = None,
               limit: ratelimit.Policy | None = None) -> Starlette:
    security = (TransportSecuritySettings(allowed_hosts=[*_LOCAL_HOSTS, *(f"{h}:*" for h in _LOCAL_HOSTS)])
                if host in LOOPBACK else TransportSecuritySettings(enable_dns_rebinding_protection=False))
    manager = StreamableHTTPSessionManager(app=build_server(), stateless=True, json_response=True,
                                           security_settings=security)
    expected = f"Bearer {token}".encode() if token else None
    limiter = ratelimit.RateLimiter(limit) if limit else None

    async def mcp_endpoint(scope: Scope, receive: Receive, send: Send) -> None:
        if expected is not None:
            given = dict(scope.get("headers") or []).get(b"authorization", b"")
            if not hmac.compare_digest(given, expected):
                await PlainTextResponse("Unauthorized", status_code=401)(scope, receive, send)
                return
        if limiter is not None and scope.get("method") == "POST":
            body = await _read_body(receive)
            if _is_tool_call(body) and (wait := limiter.hit(_client(scope))):
                seconds = math.ceil(wait)
                await JSONResponse(
                    {"jsonrpc": "2.0", "id": _request_id(body), "error": {
                        "code": RATE_LIMITED_CODE,
                        "message": f"호출이 너무 잦습니다({limiter.policy.describe()}). {seconds}초 뒤에 다시 호출하세요.",
                        "data": {"retryAfterSeconds": seconds}}},
                    status_code=429, headers={"Retry-After": str(seconds)})(scope, receive, send)
                return
            receive = _replay(body)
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


RATE_LIMITED_CODE = -32029  # JSON-RPC server-error range (-32000..-32099)


async def _read_body(receive: Receive) -> bytes:
    chunks = []
    while True:
        message = await receive()
        chunks.append(message.get("body", b""))
        if not message.get("more_body"):
            return b"".join(chunks)


def _replay(body: bytes) -> Receive:
    """The body already read, handed to the MCP transport as if it came from the client."""
    sent = False

    async def receive() -> dict:
        nonlocal sent
        if not sent:
            sent = True
            return {"type": "http.request", "body": body, "more_body": False}
        return {"type": "http.disconnect"}
    return receive


def _messages(body: bytes) -> list[dict]:
    try:
        data = json.loads(body)
    except ValueError:
        return []
    return [m for m in (data if isinstance(data, list) else [data]) if isinstance(m, dict)]


def _is_tool_call(body: bytes) -> bool:
    return any(m.get("method") == "tools/call" for m in _messages(body))


def _request_id(body: bytes) -> object:
    return next((m.get("id") for m in _messages(body) if m.get("method") == "tools/call"), None)


def _client(scope: Scope) -> str:
    """The caller's address — the token is one shared value, so it does not tell clients apart (behind a proxy, run
    uvicorn with --proxy-headers so this is the real address)."""
    client = scope.get("client")
    return client[0] if client else "unknown"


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
    limit = ratelimit.parse(os.environ.get("DATA_MCP_RATE_LIMIT"))
    uvicorn.run(create_app(s.http_host, s.http_token, limit), host=s.http_host, port=s.http_port, log_config=None)
