"""Business areas (domains) of the tools: one line each, served once as the `catalog://domains` resource (each tool
names its area in `_meta.domain`) so a client can route a request to a few areas before reading any tool schema."""

from __future__ import annotations

DOMAINS: dict[str, str] = {
    "example": "예시 — 주문 목록·주문 건수·금액(고객사·센터·상태·일/월별)",
}
