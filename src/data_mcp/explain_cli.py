"""EXPLAIN-only check of a registered query against the replica (never EXPLAIN ANALYZE).

    uv run data-mcp-explain orders --params '{"customer_ids": [1]}'
    uv run data-mcp-explain orders --params '{"customer_ids": [1], "group_by": ["created_month"]}'
"""

from __future__ import annotations

import argparse
import json
import sys
from typing import Any

from data_mcp import executor
from data_mcp.db import close_all
from data_mcp.errors import DataMcpError
from data_mcp.tools import TOOLS_BY_NAME


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="data-mcp-explain")
    ap.add_argument("tool", help="tool name (default params = the tool's example_params)")
    ap.add_argument("--params", help="JSON object of tool params")
    args = ap.parse_args(argv)

    tool = TOOLS_BY_NAME[args.tool]
    spec = tool.query
    raw = json.loads(args.params) if args.params else tool.example_params
    params = spec.params_model.model_validate(raw)

    try:
        result = executor.run(spec, params, mode="explain")
    except DataMcpError as e:
        print(f"{e.code}: {e.safe_message}", file=sys.stderr)
        return 1
    finally:
        close_all()

    plan = result.rows[0][0][0]["Plan"]
    print(f"{spec.name} @ {spec.dbname}")
    print(f"  total_cost={plan['Total Cost']}  est_rows={plan['Plan Rows']}")
    for line in _walk(plan):
        print("  " + line)
    return 0


def _walk(node: dict[str, Any], depth: int = 0) -> list[str]:
    label = node["Node Type"]
    if node.get("Index Name"):
        label += f" using {node['Index Name']}"
    if node.get("Relation Name"):
        label += f" on {node['Relation Name']}"
    lines = [f"{'  ' * depth}- {label} (rows={node['Plan Rows']}, cost={node['Total Cost']})"]
    for child in node.get("Plans", []):
        lines += _walk(child, depth + 1)
    return lines


if __name__ == "__main__":
    raise SystemExit(main())
