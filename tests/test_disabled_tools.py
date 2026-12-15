import importlib
import sys

import pytest


def _reload_tools():
    sys.modules.pop("data_mcp.tools", None)
    return importlib.import_module("data_mcp.tools")


def test_disabled_tool_is_not_listed(monkeypatch):
    monkeypatch.setenv("DATA_MCP_DISABLED_TOOLS", "orders")
    try:
        tools = _reload_tools()
        assert "orders" not in tools.TOOLS_BY_NAME
        assert any(q.name == "orders" for q in tools.all_queries())   # still guarded
    finally:
        monkeypatch.delenv("DATA_MCP_DISABLED_TOOLS")
        _reload_tools()


def test_unknown_name_stops_the_start(monkeypatch):
    monkeypatch.setenv("DATA_MCP_DISABLED_TOOLS", "ordrs")
    try:
        with pytest.raises(RuntimeError, match="ordrs"):
            _reload_tools()
    finally:
        monkeypatch.delenv("DATA_MCP_DISABLED_TOOLS")
        _reload_tools()
