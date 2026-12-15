"""Run the synthetic orders demo over MCP HTTP without an LLM API key."""

from __future__ import annotations

import argparse
import asyncio
import base64
import json
import os
from pathlib import Path

import httpx
from mcp import ClientSession, types
from mcp.client.streamable_http import streamable_http_client


async def demo(url: str, token: str, output: Path) -> None:
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    async with httpx.AsyncClient(headers=headers, timeout=150) as http:
        async with streamable_http_client(url, http_client=http) as (read, write, _):
            async with ClientSession(read, write) as session:
                initialized = await session.initialize()
                print(f"Connected to {initialized.serverInfo.name}")
                tools = await session.list_tools()
                print("Tools", [tool.name for tool in tools.tools])
                resources = await session.list_resources()
                print("Resources", [str(resource.uri) for resource in resources.resources])
                catalog = await session.read_resource("catalog://domains")
                for content in catalog.contents:
                    if isinstance(content, types.TextResourceContents):
                        print("Domains", content.text)

                result = await session.call_tool("orders", {
                    "created_from": "2026-01-01",
                    "created_to": "2026-03-31",
                    "group_by": ["created_month"],
                })
                print(json.dumps(result.structuredContent, ensure_ascii=False, indent=2))
                if result.isError:
                    raise RuntimeError("The orders tool returned an error")
                for content in result.content:
                    if (isinstance(content, types.EmbeddedResource)
                            and isinstance(content.resource, types.BlobResourceContents)
                            and content.resource.mimeType
                            == "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"):
                        output.parent.mkdir(parents=True, exist_ok=True)
                        output.write_bytes(base64.b64decode(content.resource.blob, validate=True))
                        print(f"Saved {output}")
                        return
                raise RuntimeError("The tool returned no Excel resource")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="http://127.0.0.1:8010/mcp/")
    parser.add_argument("--output", type=Path, default=Path(__file__).with_name("sample_output.xlsx"))
    args = parser.parse_args()
    asyncio.run(demo(args.url, os.environ.get("DATA_MCP_TOKEN", "demo_only"), args.output))


if __name__ == "__main__":
    main()
