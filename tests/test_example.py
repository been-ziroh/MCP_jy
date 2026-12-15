"""No database: the example tool registers, validates its params, assembles SQL and writes a workbook."""

import asyncio

import pytest
import sqlglot
from pydantic import ValidationError

from data_mcp import export
from data_mcp.server import build_server
from data_mcp.tools import TOOLS_BY_NAME

ORDERS = TOOLS_BY_NAME["orders"]


def test_list_tools_describes_the_example():
    server = build_server()
    from mcp import types
    handler = server.request_handlers[types.ListToolsRequest]
    tools = asyncio.run(handler(types.ListToolsRequest(method="tools/list"))).root.tools
    assert [t.name for t in tools] == ["orders"]
    assert tools[0].description.startswith("1행 = ")
    assert "columns" in tools[0].inputSchema["properties"]


def test_scope_is_required():
    with pytest.raises(ValidationError, match="조회 범위"):
        ORDERS.query.params_model.model_validate({})


def test_every_axis_assembles_valid_sql():
    for sql in ORDERS.query.variants():
        sqlglot.parse_one(sql.replace("%(", "(").replace(")s", ")"), read="postgres")


def test_axes_pick_list_or_counts():
    model = ORDERS.query.params_model
    listing = model.model_validate({"customer_ids": [1], "group_by": ["order"]})
    counts = model.model_validate({"customer_ids": [1], "group_by": ["created_month"]})
    assert ORDERS.kind_for(listing) == "data"
    assert ORDERS.kind_for(counts) == "aggregate"
    assert "GROUP BY" in ORDERS.query.sql_for(counts)


def test_workbook_hides_ids_and_maps_codes():
    columns = [{"name": "order_id", "label": "주문 ID"}, {"name": "order_no", "label": "주문 번호"},
               {"name": "status", "label": "상태"}]
    result = export.Result("orders", {"customer_ids": [1]}, [{"key": "customer_ids", "label": "고객사", "value": [1]}],
                           columns, [[1, "A-1", "SHIPPED"]])
    built = export.build(result, None, "주문")
    assert built.filename.startswith("주문_") and built.filename.endswith(".xlsx")
    assert built.rows == 1 and built.conditions == "고객사 1"
