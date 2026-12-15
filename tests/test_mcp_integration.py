"""Exercise HTTP MCP discovery, tool calls and an Excel resource without a database."""

import asyncio
import base64
import io
import json

import httpx
from mcp import ClientSession, types
from mcp.client.streamable_http import streamable_http_client
from openpyxl import load_workbook

from data_mcp import server
from data_mcp.executor import QueryResult
from data_mcp.http_app import create_app


def test_http_mcp_discovery_query_and_workbook(monkeypatch):
    calls = []

    async def query_result(query, params):
        calls.append(params)
        return QueryResult(
            columns=[{"name": "period", "pg_type": "text"},
                     {"name": "total", "pg_type": "int4"},
                     {"name": "amount_sum", "pg_type": "numeric"}],
            rows=[["2026-01", 2, 30000]], row_count=1, elapsed_ms=1,
        )

    monkeypatch.setattr(server, "_run", query_result)
    app = create_app(token="demo_only")

    async def exercise():
        async with app.router.lifespan_context(app):
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app),
                headers={"Authorization": "Bearer demo_only"},
            ) as http:
                async with streamable_http_client(
                    "http://localhost/mcp/", http_client=http,
                ) as (read, write, _):
                    async with ClientSession(read, write) as session:
                        initialized = await session.initialize()
                        assert initialized.serverInfo.name == "data-mcp"
                        assert initialized.capabilities.tools is not None
                        assert initialized.capabilities.resources is not None
                        tools = await session.list_tools()
                        assert [tool.name for tool in tools.tools] == ["orders"]
                        assert tools.tools[0].annotations.readOnlyHint is True
                        resources = await session.list_resources()
                        assert "catalog://domains" in [str(item.uri) for item in resources.resources]
                        catalog = await session.read_resource("catalog://domains")
                        assert "example" in json.loads(catalog.contents[0].text)

                        invalid = await session.call_tool("orders", {})
                        assert invalid.isError
                        assert invalid.structuredContent["error"]["code"] == "VALIDATION"
                        assert not calls

                        result = await session.call_tool("orders", {
                            "created_from": "2026-01-01", "created_to": "2026-03-31",
                            "group_by": ["created_month"],
                        })
                        assert not result.isError
                        assert result.structuredContent["kind"] == "aggregate"
                        assert result.structuredContent["rows"] == [["2026-01", 2, 30000]]
                        workbook_resource = next(
                            block.resource for block in result.content
                            if isinstance(block, types.EmbeddedResource)
                        )
                        assert isinstance(workbook_resource, types.BlobResourceContents)
                        workbook = load_workbook(io.BytesIO(base64.b64decode(workbook_resource.blob)))
                        assert len(workbook.sheetnames) == 2
                        values = list(workbook.worksheets[0].values)
                        assert ("2026-01", 2, 30000) in values
                        workbook.close()
                        assert len(calls) == 1

    asyncio.run(exercise())
