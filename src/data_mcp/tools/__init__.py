"""Every registered tool and resource.

Adding a tool = a new folder `tools/<domain>/<tool_name>/` with `spec.py` + `query.sql` (`base.sql` for a fact tool),
listed here.
"""

from __future__ import annotations

import os

from data_mcp.registry import QuerySpec, ResourceSpec, ToolSpec
from data_mcp.tools.example.orders import spec as orders

ALL_TOOLS: list[ToolSpec] = [
    orders.SPEC,
]

# Tools switched off without a code change (a query found wrong or too heavy): DATA_MCP_DISABLED_TOOLS=a,b. A switched
# off tool is not listed and a call to it is an unknown tool. A name that is no tool stops the start (a typo would
# leave the tool on).
DISABLED = {n.strip() for n in os.environ.get("DATA_MCP_DISABLED_TOOLS", "").split(",") if n.strip()}
if unknown := DISABLED - {t.name for t in ALL_TOOLS}:
    raise RuntimeError(f"DATA_MCP_DISABLED_TOOLS에 없는 툴: {sorted(unknown)}")
TOOLS: list[ToolSpec] = [t for t in ALL_TOOLS if t.name not in DISABLED]

DOMAINS_URI = "catalog://domains"

RESOURCES: list[ResourceSpec] = [
    ResourceSpec(
        uri=DOMAINS_URI,
        name="domain-guide",
        description="업무 영역(툴의 _meta.domain)별 한 줄 설명 — 요청을 툴 스키마를 읽기 전에 영역으로 나눌 때",
    ),
]

TOOLS_BY_NAME: dict[str, ToolSpec] = {t.name: t for t in TOOLS}
RESOURCES_BY_URI: dict[str, ResourceSpec] = {r.uri: r for r in RESOURCES}


def all_queries() -> list[QuerySpec]:
    """Every registered SQL file, step files included (as '<tool>.<step>' specs) so the static guards cover them."""
    steps = [QuerySpec(name=f"{t.name}.{st.name}", db=st.db, sql_path=st.sql_path, params_model=t.query.params_model)
             for t in ALL_TOOLS for st in t.query.steps]
    return [t.query for t in ALL_TOOLS] + steps
