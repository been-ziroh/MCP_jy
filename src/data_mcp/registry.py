"""Tool/resource registry.

A tool is one folder: `spec.py` (Pydantic params model + ToolSpec) and `query.sql`. The SQL text is
loaded once from that file and is the ONLY SQL that query can send; parameters reach it
exclusively through psycopg named placeholders (`%(name)s`).

Every query must end with a top-level `LIMIT %(_row_limit)s`. `_row_limit` is reserved: the
executor binds it (max_rows + 1) so the row cap is enforced inside PostgreSQL, not after a
full transfer.
"""

from __future__ import annotations

import os
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from functools import cache
from pathlib import Path
from typing import Any, ClassVar, Literal, Self, get_args, get_origin

import sqlglot
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from data_mcp import facts
from data_mcp.facts import Fact

ROW_LIMIT_KEY = "_row_limit"


_PLACEHOLDER = re.compile(r"%\((\w+)\)s")

# Database key → database name. Add a key per database the tools read.
DbKey = Literal["main"]

DBNAMES: dict[str, str] = {
    "main": os.environ.get("DATA_MCP_DB_NAME", "app"),
}


@dataclass(frozen=True)
class Period:
    """The date range one call covers (a pair of date params, both ends included) and the longest range one call may
    take — longer is refused, never cut into parts."""

    start_field: str
    end_field: str
    start: date
    end: date
    max_days: int | None = None

    def too_long(self) -> bool:
        return self.max_days is not None and (self.end - self.start).days + 1 > self.max_days


ANY = "any"  # the value that switches off a filter that is on by default (default_filters)


class Params(BaseModel):
    """Base for every params model: unknown fields are rejected, values are immutable."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    # Filters that apply unless the call says ANY (a policy default, e.g. 정상 출고): always shown in applied().
    default_filters: ClassVar[tuple[str, ...]] = ()

    @model_validator(mode="before")
    @classmethod
    def _one_value_is_a_list(cls, data: Any) -> Any:
        """A list condition given one value ('NORMAL') is that one-item list."""
        if not isinstance(data, dict):
            return data
        return {k: [v] if isinstance(v, str | int) and not isinstance(v, bool) and k in cls.model_fields
                and _is_list_field(cls, k) else v for k, v in data.items()}

    @model_validator(mode="after")
    def _period_has_a_start(self) -> Self:
        """An end date alone would read from the beginning of the data — never what '11월 2일' meant."""
        for name in type(self).model_fields:
            start = f"{name[:-3]}_from"
            if name.endswith("_to") and start in type(self).model_fields \
                    and getattr(self, name) is not None and getattr(self, start) is None:
                raise ValueError(f"{name}만 있고 {start}가 없습니다 — 기간은 시작과 끝을 함께 준다(하루면 같은 날짜)")
        return self

    def to_bind(self) -> dict[str, Any]:
        """Flat dict whose keys are exactly the SQL placeholders (minus `_row_limit`). ANY is no filter (null)."""
        return {k: None if v == ANY or v == [ANY] else v for k, v in self.model_dump(mode="python").items()}

    def date_range(self) -> Period | None:
        """The call's period when the tool declares one (the server checks its length and says how to cut it)."""
        return None

    # Fields a `tab` fills in (its flags or tags): with a tab given they are not separate conditions.
    tab_fields: ClassVar[tuple[str, ...]] = ()

    def applied(self) -> list[dict[str, Any]]:
        """The conditions this call ran with, for any client to show: [{key, label, value}]. Given fields and the
        default filters (None when switched off with ANY); a period is one entry (period: true,
        value [from, to]);
        group_by is the axis words (empty = one total row)."""
        by_tab = set(self.tab_fields) if getattr(self, "tab", None) is not None else set()
        out: list[dict[str, Any]] = []
        for name in type(self).model_fields:
            value = getattr(self, name)
            if name in by_tab or (name not in self.model_fields_set and name not in self.default_filters):
                continue
            if value == ANY or value == [ANY]:
                value = None
            if name == "group_by":
                out.append({"key": name, "label": "1행 단위", "value": [facts.AXIS_LABELS.get(a, a) for a in value or ()]})
            elif name.endswith("_to") and f"{name[:-3]}_from" in type(self).model_fields:
                continue  # with its _from
            elif name.endswith("_from") and f"{name[:-5]}_to" in type(self).model_fields:
                stem = name[:-5]
                out.append({"key": stem, "label": field_label(type(self), name), "period": True,
                            "value": [_iso(value), _iso(getattr(self, f"{stem}_to"))]})
            else:
                out.append({"key": name, "label": field_label(type(self), name), "value": _iso(value)})
        return out


CLOSING_DAY_START_HOUR = 4  # 마감일 하루 = 04시 ~ 다음 날 04시 전. 다른 시각은 closed_since·closed_until


def closed_since() -> Any:
    return Field(default=None,
                 description="마감 시각 시작(KST, 그 시각부터). 마감일 하루는 기본 04시 ~ 다음 날 04시라, 요청이 다른 시각"
                             "('자정 기준'·'A일 3시 ~ B일 3시')을 말할 때만 closed_from 대신 closed_until과 함께. 끝을 시각으로 "
                             "말하면 그 시각 그대로('6/22 03시 ~ 7/6 03시' = '2026-06-22T03:00' ~ '2026-07-06T03:00'), 끝을 날짜로 "
                             "말하면 그 날짜 다음 날('9/11부터 10/7까지 자정 기준' = '2026-09-11T00:00' ~ '2026-10-08T00:00', "
                             "'9월 3시 기준' = '2026-09-01T03:00' ~ '2026-10-01T03:00')")


def closed_until() -> Any:
    return Field(default=None, description="마감 시각 끝(KST, 그 시각 전까지 — 포함하지 않음). closed_since와 함께")


def closed_day_start_hour() -> Any:
    """Internal: the KST hour closing days start at, read off closed_since/closed_until (not in the tool schema)."""
    return Field(default=CLOSING_DAY_START_HOUR, ge=0, le=23, description="마감일 하루가 시작되는 시각")


class ClosedHours(Params):
    """A closing period cut at a KST hour ('04시 기준', '6/22 03시 ~ 7/6 03시') is given as two instants,
    closed_since (included) and closed_until (excluded). The server turns them into closing days and their hour —
    closed_from, closed_to (the day before closed_until) and closed_day_start_hour — so no model counts days. Each
    filter declares `closed_since`/`closed_until` next to closed_to and `closed_day_start_hour` hidden from the schema."""

    @model_validator(mode="before")
    @classmethod
    def _hours(cls, data: Any) -> Any:
        if not isinstance(data, dict):
            return data
        if "closed_day_start_hour" in data:
            raise ValueError("마감 시각 경계는 closed_since·closed_until로 줍니다")
        since, until = data.get("closed_since"), data.get("closed_until")
        if since is None and until is None:
            return data
        if since is None or until is None:
            raise ValueError("closed_since와 closed_until은 함께 줍니다")
        since, until = (v if isinstance(v, datetime) else datetime.fromisoformat(str(v)) for v in (since, until))
        if since.minute or since.second or until.minute or until.second:
            raise ValueError("closed_since·closed_until은 정시로 줍니다(예: '2026-07-06T03:00')")
        if since.hour != until.hour:
            raise ValueError(f"closed_since({since.hour}시)와 closed_until({until.hour}시)의 시각이 다릅니다 — "
                             "마감일 하루의 경계는 하나입니다")
        first, last = since.date(), until.date() - timedelta(days=1)
        if last < first:
            raise ValueError("closed_until은 closed_since보다 하루 이상 뒤여야 합니다")
        days = {}
        for name, bound in (("closed_from", first), ("closed_to", last)):
            given = data.get(name)
            # closed_from/closed_to may narrow the days, inside the instants
            day = date.fromisoformat(str(given)) if given is not None else bound
            if not first <= day <= last:
                raise ValueError(f"{name}는 closed_since·closed_until 안({first} ~ {last})이어야 합니다")
            days[name] = day.isoformat()
        return {**data, **days, "closed_day_start_hour": since.hour}

    def to_bind(self) -> dict[str, Any]:
        binds = super().to_bind()
        binds.pop("closed_since", None)  # already turned into closed_from/closed_to + closed_day_start_hour
        binds.pop("closed_until", None)
        return binds

    def applied(self) -> list[dict[str, Any]]:
        out = super().applied()
        since, until = getattr(self, "closed_since", None), getattr(self, "closed_until", None)
        if since is None:  # 마감일 날짜만: 하루의 경계 시각을 조건에 적는다(자정으로 읽히지 않게)
            hour = getattr(self, "closed_day_start_hour", CLOSING_DAY_START_HOUR)
            return [{**c, "label": f"{c['label']}({hour:02d}시 경계)"} if c["key"] == "closed" else c for c in out]
        hidden = {"closed", "closed_since", "closed_until", "closed_day_start_hour"}
        at = next((i for i, c in enumerate(out) if c["key"] in hidden), len(out))
        rest = [c for c in out if c["key"] not in hidden]
        stamp = "%Y-%m-%d %H:%M"
        return [*rest[:at], {"key": "closed_at", "label": "마감 시각", "period": True,
                             "value": [since.strftime(stamp), until.strftime(stamp)]}, *rest[at:]]


class ScopedParams(Params):
    """Params of a data/aggregate tool: at least one scope field must be set, so no call reads a
    whole table by accident. Each tool declares which of its fields count as scope (customer,
    centre, target IDs, codes, periods). Lookup tools (small dimension lists) use plain Params."""

    scope_fields: ClassVar[tuple[str, ...]] = ()

    @model_validator(mode="after")
    def _require_scope(self) -> Self:
        if self.scope_fields and all(getattr(self, f) is None for f in self.scope_fields):
            raise ValueError("조회 범위를 하나 이상 지정해야 합니다: " + ", ".join(type(self).scope_labels()))
        return self

    @classmethod
    def scope_labels(cls) -> list[str]:
        return list(dict.fromkeys(field_label(cls, f) for f in cls.scope_fields))


def like_literal(value: str) -> str:
    """`value` for a LIKE pattern, literally: `\\`, `%`, `_` are escaped (PostgreSQL's default LIKE escape is `\\`),
    so a user's '50%' or 'A_1' is not a wildcard. The one place every partial or prefix match escapes."""
    return re.sub(r"([\\%_])", r"\\\1", value)


def name_key(value: str) -> str:
    """A name compared without spaces, brackets, '_', '.', '·', '-' and case ('스마트스토어 물류사' = '스마트스토어(물류사)'),
    the same as SQL `lower(regexp_replace(col, '[][[:space:]()_.·-]', '', 'g'))`."""
    return re.sub(r"[\][\s()_.·-]", "", value).lower()


def contains_pattern(value: str) -> str:
    """ILIKE pattern matching `value` anywhere, literally."""
    return "%" + like_literal(value) + "%"


class PartialMatch:
    """Mixin for params whose `partial_fields` are matched partially. A list field binds `<field>_patterns` =
    [contains_pattern(v), ...], used as `col ILIKE ANY(%(<field>_patterns)s::text[])`; a str field binds
    `<field>_pattern`, used as `col ILIKE %(<field>_pattern)s`. None when unset; the exact branch keeps the raw field."""

    partial_fields: ClassVar[tuple[str, ...]] = ()
    # Str fields also bound as `<field>_key_pattern`: the name without spaces, brackets, '_', '.', '·', '-' and case,
    # for `regexp_replace(col, '[][[:space:]()_.·-]', '', 'g') ILIKE %(<field>_key_pattern)s` (name_key, escaped once).
    name_fields: ClassVar[tuple[str, ...]] = ()

    def to_bind(self) -> dict[str, Any]:
        binds = super().to_bind()  # type: ignore[misc]
        for f in self.partial_fields:
            value = getattr(self, f)
            if _is_list_field(type(self), f):  # type: ignore[arg-type]
                binds[f"{f}_patterns"] = [contains_pattern(v) for v in value] if value else None
            else:
                binds[f"{f}_pattern"] = contains_pattern(value) if value else None
        for f in self.name_fields:  # a name also matched without spaces, brackets and case
            value = getattr(self, f)
            binds[f"{f}_key_pattern"] = contains_pattern(name_key(value)) if value else None
        return binds


def _is_list_field(model: type[BaseModel], name: str) -> bool:
    ann = model.model_fields[name].annotation
    return any(get_origin(a) is list for a in (ann, *get_args(ann)))


def _iso(value: Any) -> Any:
    return value.isoformat() if isinstance(value, date) else value


def field_label(model: type[BaseModel], name: str) -> str:
    """Short Korean label of a params field from its description: '고객사 auth ID 목록. …' → '고객사'."""
    text = re.split(r"[(:.—]", model.model_fields[name].description or name)[0].strip()
    text = re.sub(r"\s*(시작|끝)$", "", text)
    text = re.sub(r"\s*(auth ID 목록|ID 목록|목록)$", "", text)
    return text or name


class NoParams(Params):
    pass


class FactAxes:
    """Mixin for a fact tool's params: `group_by` picks the axes the SQL is assembled from — it is never a bind.
    The params class sets `fact`; a fact without a total row (allow_empty=False) needs `axes_example` for the
    message when group_by is missing."""

    fact: ClassVar[Fact]
    axes_example: ClassVar[str] = ""

    @model_validator(mode="before")
    @classmethod
    def _axes(cls, data: Any) -> Any:
        if isinstance(data, dict) and data.get("group_by") == []:  # an empty axis list is no axis
            data = {**data, "group_by": None}
        if isinstance(data, dict) and data.get("group_by") and (
                err := facts.check(cls.fact, tuple(dict.fromkeys(data["group_by"])))):
            raise ValueError(err)
        return data

    @field_validator("group_by", check_fields=False)
    @classmethod
    def _dedupe(cls, v: list[str] | None) -> list[str] | None:
        return None if v is None else list(dict.fromkeys(v))

    @model_validator(mode="after")
    def _axes_required(self) -> Self:
        # Runs after the filter's scope and period checks: an empty call first gets the same '조회 범위' message as
        # every other tool.
        if not self.group_by and not self.fact.allow_empty:  # type: ignore[attr-defined]
            raise ValueError(f"group_by(1행을 나눌 축)가 필요합니다. 예: {self.axes_example}")
        return self

    def to_bind(self) -> dict[str, Any]:
        binds = super().to_bind()  # type: ignore[misc]
        binds.pop("group_by", None)
        return binds


@dataclass(frozen=True)
class Step:
    """A fixed lookup run before a tool's main query, possibly on another database: the first column of its
    rows becomes the list bind `out` for the steps after it and the main query (IDs, or 'id=code' pairs for a value the
    main query looks up per row). Code only passes the list;
    every filter and GROUP BY stays in the registered SQL. With `when` (a params field), the step runs only when that
    field is given; with `unless`, only when it is not. A skipped step leaves `out` NULL and the main query's condition
    on it is off."""

    name: str
    db: DbKey
    sql_path: Path
    out: str
    when: str = ""
    unless: str = ""

    @property
    def sql(self) -> str:
        return _load_sql(self.sql_path)

    @property
    def dbname(self) -> str:
        return DBNAMES[self.db]


@dataclass(frozen=True)
class QuerySpec:
    name: str
    db: DbKey
    sql_path: Path
    params_model: type[Params]
    steps: tuple[Step, ...] = ()
    # A fact tool: `sql_path` is the fact's base.sql and the query is assembled per call from the chosen axes.
    fact: Fact | None = None

    @property
    def sql(self) -> str:
        """The registered SQL. For a fact tool, the assembly with every axis (one per exclusive group) — the
        representative text the static guards and label checks read; `variants` has every assembly."""
        if self.fact is None:
            return _load_sql(self.sql_path)
        return facts.compile_sql(self.fact, max(facts.all_group_bys(self.fact), key=len))

    def sql_for(self, params: Params) -> str:
        """The SQL one call sends: the registered file, or the fact assembled for the call's axes."""
        if self.fact is None:
            return self.sql
        return facts.compile_sql(self.fact, tuple(getattr(params, "group_by", None) or ()))

    def variants(self) -> list[str]:
        if self.fact is None:
            return [self.sql]
        return [facts.compile_sql(self.fact, g) for g in facts.all_group_bys(self.fact)]

    @property
    def dbname(self) -> str:
        return DBNAMES[self.db]


@dataclass(frozen=True)
class ToolSpec:
    query: QuerySpec
    domain: str
    screen: str
    description: str
    coverage: list[str]
    not_covered: list[str]
    example_params: dict[str, Any]
    output_notes: dict[str, str] = field(default_factory=dict)
    # "lookup": small dimension results the LLM reads to resolve names → IDs.
    # "aggregate": a few rows of counts/totals the LLM reads to answer "how many" questions.
    # "data": request data — the agent keeps the rows out of the LLM and writes them to the file.
    # "fact": a fact tool whose kind depends on the call — the record list or a detail axis (SKU, order …) is "data",
    # totals by period/centre/… are "aggregate" (see kind_for).
    kind: Literal["data", "lookup", "aggregate", "fact"] = "data"
    # What one result row is ('송장 1건', 'SKU × 기간'); shown as the description's first line '1행 = …'.
    grain: str = ""
    # Requests in the user's own words that this tool is for.
    use_for: tuple[str, ...] = ()
    # Nearby requests that belong to another tool: (request, tool name).
    not_for: tuple[tuple[str, str], ...] = ()
    # A sentence about this call's result for the client (e.g. which looked-up IDs are not of this kind), or None.
    result_note: Callable[[Any, Any], str | None] | None = None

    @property
    def name(self) -> str:
        return self.query.name

    def kind_for(self, params: Params) -> str:
        """The kind of one call's result: the static kind, or for a fact tool data (record list) / aggregate."""
        if self.kind != "fact":
            return self.kind
        assert self.query.fact is not None
        return "data" if facts.is_detail(self.query.fact, tuple(getattr(params, "group_by", None) or ())) else "aggregate"

    @property
    def columns(self) -> tuple[str, ...]:
        """Output column names, read from the outer SELECT of the registered SQL (every axis's columns for a fact)."""
        if self.query.fact is not None:
            fact = self.query.fact
            return tuple(dict.fromkeys([*(c for cols in facts.axis_columns(fact).values() for c in cols),
                                        *(m.alias for m in fact.measures)]))
        return output_columns(self.query.sql_path)

    def full_description(self) -> str:
        """Description shown to MCP clients: row unit, purpose and rules, example requests, nearby tools, what it does
        not cover, output columns, and the scope rule that JSON Schema cannot express."""
        parts = [f"1행 = {self.grain}. {self.description}" if self.grain else self.description]
        if self.use_for:
            parts.append("이런 요청: " + " · ".join(f"'{u}'" for u in self.use_for))
        if self.not_for:
            parts.append("다른 툴: " + " / ".join(f"{req} → {tool}" for req, tool in self.not_for))
        if self.not_covered:
            parts.append("지원 안 함: " + " / ".join(self.not_covered))
        if self.query.fact is not None:
            fact = self.query.fact
            per_axis = " / ".join(f"{axis} → {', '.join(cols)}" for axis, cols in facts.axis_columns(fact, marked=True).items())
            parts.append(f"나오는 컬럼: {per_axis} / 수량 → {', '.join(dict.fromkeys(m.alias for m in fact.measures))} "
                         "(고른 축의 컬럼만 나온다)")
        else:
            parts.append("나오는 컬럼: " + ", ".join(self.columns))
        model = self.query.params_model
        if issubclass(model, ScopedParams) and model.scope_fields:
            parts.append(f"조회 범위: 다음 중 하나 이상 필수 — {', '.join(model.scope_labels())}")
        return "\n".join(parts)

    def filter_note(self, params: Params, result: Any) -> str | None:
        """A fact filter on a base column (facts.Filter) was given and nothing matched: say so plainly, with how the
        filter matches, so an empty file or a zero is not taken for an answer. No reading of the user's words."""
        fact = self.query.fact
        given = [f for f in (fact.filters if fact else ()) if getattr(params, f.param, None)]
        if not given:
            return None
        assert fact is not None
        names = [c["name"] for c in result.columns]
        measures = [names.index(m.alias) for m in fact.measures if m.alias in names]
        total_is_zero = result.row_count == 1 and measures and all(
            float(result.rows[0][i] or 0) == 0 for i in measures)
        if result.row_count and not total_is_zero:
            return None
        said = " · ".join(f"{field_label(type(params), f.param)} {', '.join(map(repr, getattr(params, f.param)))}"
                          f"({'이름에 이 글자가 든 것' if f.partial else '값이 같은 것'})" for f in given)
        return f"조건에 맞는 행이 없습니다: {said}"

    def input_schema(self) -> dict[str, Any]:
        schema = self.query.params_model.model_json_schema()
        schema.pop("title", None)
        return schema


@cache
def output_columns(sql_path: Path) -> tuple[str, ...]:
    stmt = sqlglot.parse_one(_PLACEHOLDER.sub("NULL", _load_sql(sql_path)).replace("%%", "%"), read="postgres")
    return tuple(e.alias_or_name for e in stmt.expressions)


@dataclass(frozen=True)
class ResourceSpec:
    uri: str
    name: str
    description: str  # the server generates the content (domain guide, metric catalog)


@cache
def _load_sql(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def fact_query(fact: Fact, name: str, db: DbKey, params_model: type[Params],
               steps: tuple[Step, ...] = ()) -> QuerySpec:
    """QuerySpec of a fact tool: the SQL is assembled from `fact` (its base.sql is the registered file)."""
    return QuerySpec(name=name, db=db, sql_path=fact.base_path, params_model=params_model, fact=fact, steps=steps)


def query(module_file: str, name: str, db: DbKey, params_model: type[Params],
          steps: tuple[Step, ...] = ()) -> QuerySpec:
    """Build a QuerySpec whose SQL is `query.sql` in the tool's own folder (next to its spec.py)."""
    return QuerySpec(name=name, db=db, sql_path=Path(module_file).with_name("query.sql"),
                     params_model=params_model, steps=steps)


def step(module_file: str, filename: str, db: DbKey, out: str, when: str = "", unless: str = "") -> Step:
    """A Step whose SQL is `filename` in the folder of `module_file` (the tool's own, a shared lookup, or the metric
    whose definition it borrows)."""
    return Step(name=filename.removesuffix(".sql"), db=db, sql_path=Path(module_file).with_name(filename), out=out,
                when=when, unless=unless)
