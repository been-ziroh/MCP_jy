"""example · 주문 — 주문 사실: 목록(주문 1건) 또는 고른 축별 주문 건수·금액. fact 툴의 형태를 보여 주는 예시."""

from __future__ import annotations

from datetime import date, datetime
from pathlib import Path
from typing import ClassVar, Literal
from zoneinfo import ZoneInfo

from pydantic import Field

from data_mcp.facts import Dim, Fact, Measure, day_month
from data_mcp.registry import FactAxes, Period, ScopedParams, ToolSpec, fact_query

LIST_COLUMNS = ("order_id", "order_no", "customer_id", "center_id", "status", "amount", "created_at")

OrderStatus = Literal["CREATED", "SHIPPED", "CANCELED"]

ORDERS = Fact(
    name="orders",
    base_path=Path(__file__).with_name("base.sql"),
    allow_empty=True,
    exclusive=(("created_day", "created_month"),),
    dims=(
        Dim("order", keys=(("base.order_id", "order_id"),), unique=True,
            row_cols=tuple((f"base.{c}", c) for c in LIST_COLUMNS), order="base.order_id DESC"),
        *day_month("created", "base.created_at"),
        Dim("customer", keys=(("base.customer_id", "customer_id"),)),
        Dim("center", keys=(("base.center_id", "center_id"),)),
        Dim("status", keys=(("base.status", "status"),)),
    ),
    measures=(
        Measure("total", "COUNT(*)::int"),
        Measure("amount_sum", "SUM(base.amount)"),
    ),
)

Axis = Literal["order", "customer", "center", "status", "created_day", "created_month"]


class OrderParams(FactAxes, ScopedParams):
    fact: ClassVar[Fact] = ORDERS
    scope_fields = ("customer_ids", "center_ids", "created_from", "created_to")

    customer_ids: list[int] | None = Field(default=None, min_length=1, description="고객 ID 목록")
    center_ids: list[int] | None = Field(default=None, min_length=1, description="매장 ID 목록")
    statuses: list[OrderStatus] | None = Field(
        default=None, min_length=1, description="주문 상태: CREATED(접수) / SHIPPED(출고) / CANCELED(취소)")
    created_from: date | None = Field(default=None, description="생성일 시작(KST, 포함)")
    created_to: date | None = Field(default=None, description="생성일 끝(KST, 포함)")
    group_by: list[Axis] | None = Field(
        default=None, min_length=1,
        description="['order'] = 주문 목록(주문 1건 1행, 파일). 그 밖의 축은 주문 건수·금액을 나눈다(없으면 전체 1행): "
                    "customer / center / status / created_day·created_month(KST 자정 경계). 기간 축은 하나만")

    def date_range(self) -> Period | None:
        if self.created_from is None:
            return None
        return Period("created_from", "created_to", self.created_from, self.created_to or datetime.now(ZoneInfo("Asia/Seoul")).date(), max_days=93)


SPEC = ToolSpec(
    query=fact_query(ORDERS, "orders", "main", OrderParams),
    domain="example",
    kind="fact",
    screen="주문 > 주문 목록",
    grain="group_by=['order']면 주문 1건(목록), 아니면 고른 축 묶음 1개(축이 없으면 전체 1행)",
    description="가상 쇼핑몰 주문 데이터. 취소 주문도 포함하며 statuses로 상태를 제한한다. 목록은 주문 1건 1행, 건수·금액은 고른 축으로 나눈다. 기간 기준을 말하지 않으면 생성일.",
    use_for=("이번 달 주문 목록", "고객별 주문 건수", "일별 주문 금액 합계"),
    not_for=(),
    coverage=["주문 목록, 고객·매장·상태·일/월별 주문 건수·금액"],
    not_covered=["주문 생성·수정", "개인정보(수령인 이름·주소·연락처)"],
    example_params={"customer_ids": [1], "created_from": "2026-01-01", "created_to": "2026-01-31"},
    output_notes={
        "order_id": "주문 ID",
        "order_no": "주문 번호",
        "status": "CREATED(접수) / SHIPPED(출고) / CANCELED(취소)",
        "created_at": "생성 일시(UTC ISO, 엑셀에서는 KST)",
        "period": "생성 일(YYYY-MM-DD) 또는 월(YYYY-MM), KST",
        "total": "주문 건수",
        "amount_sum": "주문 금액 합계",
    },
)
