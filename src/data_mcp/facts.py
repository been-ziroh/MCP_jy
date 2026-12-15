"""Fact tools: one verified row set (base.sql) re-cut along declared axes.

A fact is `base.sql` — the screen's FROM/JOIN/WHERE, moved verbatim, selecting the screen list's rows — plus declared
dimensions and measures. When the list repeats a record (a request × its rounds), the fact says so with `fans_out`
and every measure must count DISTINCT records. `compile` assembles only the outer layer:

    WITH base AS (<base.sql>)
    , g AS (SELECT <axis keys>, <measures> FROM base [WHERE <filters>] GROUP BY <axis keys>)
    SELECT <axis keys + attributes> , <measures> FROM g <attribute joins> ORDER BY <axis keys> LIMIT %(_row_limit)s

Every fragment is a constant declared in code or a registered file; the axis set comes from a validated Literal
list. Nothing the caller sends becomes SQL text — values still reach the query only through `%(name)s` binds.
"""

from __future__ import annotations

from dataclasses import dataclass
from functools import cache
from itertools import combinations
from pathlib import Path

Col = tuple[str, str]  # (SQL expression, output alias)


# group_by axis names → words for the applied conditions ('1행 단위 SKU × 월').
AXIS_LABELS = {
    "day": "일", "month": "월", "customer": "고객사", "center": "센터", "order": "주문", "status": "상태",
    "created_day": "생성일(일)", "created_month": "생성일(월)",
}


@dataclass(frozen=True)
class Dim:
    """One axis. `keys` are GROUP BY expressions over base columns; `carry` are aggregates kept per group for the
    attributes only (not shown); `join` + `attrs` attach descriptive columns after grouping (they cannot change the
    row count: every join is on the group key). `implies` are axes that depend on this one and come along with it.
    `when` attaches attributes only while another axis is also chosen — (axis, SQL expression, alias) — for values
    that are one fixed value per row only at that finer grain (e.g. the name at shipping time, per invoice).
    `cap_days` is the longest period allowed when this axis is chosen.

    A `unique` axis is the fact's own record (e.g. one invoice): chosen alone, the result is the screen list itself —
    `row_cols` straight from base in `order`, no GROUP BY, no measures."""

    name: str
    keys: tuple[Col, ...]
    carry: tuple[Col, ...] = ()
    join: str = ""
    attrs: tuple[Col, ...] = ()
    implies: tuple[str, ...] = ()
    when: tuple[tuple[str, str, str], ...] = ()
    cap_days: int | None = None
    unique: bool = False
    detail: bool = False  # rows at this grain are request data (a file), not a few totals the model reads
    row_cols: tuple[Col, ...] = ()
    order: str = ""

    def attrs_for(self, axes: frozenset[str]) -> tuple[Col, ...]:
        return (*self.attrs, *((sql, alias) for axis, sql, alias in self.when if axis in axes))


KST = "AT TIME ZONE 'Asia/Seoul'"


def day_month(stem: str, ts: str, local: bool = False) -> tuple[Dim, Dim]:
    """The `<stem>_day` and `<stem>_month` period axes of one timestamp (one 'period' column): KST midnight days, or
    `ts` as given when it is already a local time (e.g. shifted to a closing hour)."""
    expr = ts if local else f"{ts} {KST}"
    return (Dim(f"{stem}_day", keys=((f"TO_CHAR({expr}, 'YYYY-MM-DD')", "period"),)),
            Dim(f"{stem}_month", keys=((f"TO_CHAR({expr}, 'YYYY-MM')", "period"),)))


@dataclass(frozen=True)
class Measure:
    """An aggregate over base rows. `with_axis`/`without_axis` say at which grains it means something
    (e.g. a distinct invoice count is always 1 once invoices are an axis)."""

    alias: str
    sql: str
    with_axis: str | None = None
    without_axis: str | None = None

    def applies(self, axes: frozenset[str]) -> bool:
        return ((self.with_axis is None or self.with_axis in axes)
                and (self.without_axis is None or self.without_axis not in axes))


@dataclass(frozen=True)
class Filter:
    """A filter on a base column the screen shows but does not filter on (e.g. an invoice's box name or country).
    It picks a subset of the verified base rows before grouping, so lists and counts agree. `param` is the tool's
    list field; `partial` matches any value as a literal substring (bind `<param>_patterns` from PartialMatch),
    otherwise exactly."""

    param: str
    column: str
    partial: bool = False

    def sql(self) -> str:
        if self.partial:
            return (f"(%({self.param})s::text[] IS NULL"
                    f" OR {self.column} ILIKE ANY(%({self.param}_patterns)s::text[]))")
        return f"(%({self.param})s::text[] IS NULL OR {self.column} = ANY(%({self.param})s::text[]))"


@dataclass(frozen=True)
class Fact:
    name: str
    base_path: Path
    dims: tuple[Dim, ...]          # declaration order = column and ORDER BY order
    measures: tuple[Measure, ...]
    always: tuple[str, ...] = ()   # axes in every result (e.g. the customer, part of the SKU key)
    exclusive: tuple[tuple[str, ...], ...] = ()  # at most one axis of each group (e.g. day / month)
    requires: tuple[tuple[str, tuple[str, ...], str], ...] = ()  # (axis, the axes it must come with, their name) —
    #   e.g. the order axis only with the ledger's invoice and sku: alone it would be one more grain to guess between
    allow_empty: bool = False      # no axis = one total row (a count tool's default)
    fans_out: bool = False         # base repeats a record (LEFT JOIN of its children): measures must be DISTINCT
    filters: tuple[Filter, ...] = ()

    def __post_init__(self) -> None:
        if self.fans_out:
            loose = [m.alias for m in self.measures if "DISTINCT" not in m.sql.upper()]
            if loose:
                raise ValueError(f"{self.name}: base repeats records, so measures must count DISTINCT — {loose}")

    def dim(self, name: str) -> Dim:
        return next(d for d in self.dims if d.name == name)

    @property
    def axis_names(self) -> tuple[str, ...]:
        return tuple(d.name for d in self.dims if d.name not in self.always)



def check(fact: Fact, group_by: tuple[str, ...]) -> str | None:
    """Why an axis set is invalid (shown to the model as a validation message), or None."""
    if not group_by and not fact.allow_empty:
        return "group_by(1행을 나눌 축)가 필요합니다"
    for group in fact.exclusive:
        if len(set(group_by) & set(group)) > 1:
            return f"group_by의 {'/'.join(group)}는 하나만 지정합니다"
    for axis, grain, name in fact.requires:
        if axis in group_by and not set(grain) <= set(group_by):
            return f"group_by의 {axis}는 {name}으로만 씁니다: {list(grain)}"
    for d in fact.dims:
        if d.unique and d.name in group_by and len(group_by) > 1:
            return f"group_by의 {d.name}(건별 목록)은 다른 축과 함께 쓰지 않습니다 — 목록은 ['{d.name}']만"
    return None


def record_dim(fact: Fact, group_by: tuple[str, ...]) -> Dim | None:
    """The unique axis when the call asks for the record list itself."""
    return next((d for d in fact.dims if d.unique and d.name in group_by), None)


def is_detail(fact: Fact, group_by: tuple[str, ...]) -> bool:
    """True when the call's rows are request data (record list or a detail axis such as SKU/order)."""
    return any(d.unique or d.detail for d in fact.dims if d.name in group_by)


def resolve(fact: Fact, group_by: tuple[str, ...]) -> frozenset[str]:
    """Chosen axes + always-on axes + implied axes."""
    axes, todo = set(), [*fact.always, *group_by]
    while todo:  # follow implies to the end (invoice → channel → channel_type)
        name = todo.pop()
        if name not in axes:
            axes.add(name)
            todo += fact.dim(name).implies
    return frozenset(axes)


def cap_days(fact: Fact, group_by: tuple[str, ...]) -> int | None:
    caps = [d.cap_days for d in fact.dims if d.name in resolve(fact, group_by) and d.cap_days is not None]
    return min(caps) if caps else None


def compile_sql(fact: Fact, group_by: tuple[str, ...]) -> str:
    return _compile(fact, resolve(fact, group_by))


@cache
def _compile(fact: Fact, axes: frozenset[str]) -> str:
    base = fact.base_path.read_text(encoding="utf-8").rstrip().rstrip(";")
    where = ("\nWHERE " + "\n  AND ".join(f.sql() for f in fact.filters)) if fact.filters else ""
    record = next((d for d in fact.dims if d.unique and d.name in axes), None)
    if record is not None:
        return (f"WITH base AS (\n{base}\n)\n"
                + "SELECT\n    " + ",\n    ".join(f"{sql} AS {alias}" for sql, alias in record.row_cols)
                + f"\nFROM base{where}\nORDER BY {record.order}\nLIMIT %(_row_limit)s")
    dims = [d for d in fact.dims if d.name in axes]
    keys = [k for d in dims for k in d.keys]
    inner = [f"{sql} AS {alias}" for sql, alias in keys]
    inner += [f"{sql} AS {alias}" for d in dims for sql, alias in d.carry]
    measures = [m for m in fact.measures if m.applies(axes)]
    inner += [f"{m.sql} AS {m.alias}" for m in measures]
    outer = []
    for d in dims:
        outer += [f"g.{alias}" for _, alias in d.keys]
        outer += [f"{sql} AS {alias}" for sql, alias in d.attrs_for(axes)]
    outer += [f"g.{m.alias}" for m in measures]
    joins = "".join(f"\n{d.join}" for d in dims if d.join)
    group = f"\nGROUP BY {', '.join(str(i) for i in range(1, len(keys) + 1))}" if keys else ""
    order = f"ORDER BY {', '.join(f'g.{alias}' for _, alias in keys)}\n" if keys else ""
    return (
        f"WITH base AS (\n{base}\n)\n"
        f", g AS (\nSELECT\n    " + ",\n    ".join(inner)
        + f"\nFROM base{where}{group}\n)\n"
        + "SELECT\n    " + ",\n    ".join(outer)
        + f"\nFROM g{joins}\n"
        + order
        + "LIMIT %(_row_limit)s"
    )


def columns(fact: Fact, group_by: tuple[str, ...]) -> tuple[str, ...]:
    record = record_dim(fact, group_by)
    if record is not None:
        return tuple(alias for _, alias in record.row_cols)
    axes = resolve(fact, group_by)
    out = [a for d in fact.dims if d.name in axes for a in (*(k for _, k in d.keys), *(a for _, a in d.attrs_for(axes)))]
    return (*out, *(m.alias for m in fact.measures if m.applies(axes)))


def axis_columns(fact: Fact, marked: bool = False) -> dict[str, tuple[str, ...]]:
    """Columns each axis adds (always-on axes under '항상'). `marked` notes a column that needs another axis too
    ('sku_name_at_ship(+invoice)') — for the tool description."""
    out: dict[str, tuple[str, ...]] = {}
    for d in fact.dims:
        when = tuple(f"{a}(+{axis})" if marked else a for axis, _, a in d.when)
        cols = (tuple(a for _, a in d.row_cols) if d.unique else
                (*(k for _, k in d.keys), *(a for _, a in d.attrs), *when))
        key = "항상" if d.name in fact.always else d.name
        out[key] = out.get(key, ()) + cols
    return out


@cache
def all_group_bys(fact: Fact) -> list[tuple[str, ...]]:
    """Every valid axis set, for the static guards."""
    names = fact.axis_names
    combos = [c for n in range(len(names) + 1) for c in combinations(names, n)]
    return [c for c in combos if check(fact, c) is None]
