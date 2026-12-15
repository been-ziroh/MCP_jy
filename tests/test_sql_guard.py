"""Static guard over every SQL a tool can send (each fact axis combination included), before it ever reaches a
database. A new tool is covered by being registered: no per-tool test to remember.

- one read statement only: a single SELECT (WITH … SELECT), no INSERT/UPDATE/DELETE/DDL anywhere
- no SELECT * / t.*: a column added to a table later must not reach a result unreviewed
- no column whose name says personal data or a secret (FORBIDDEN_COLUMNS), not even in WHERE
- values only through named binds %(name)s, each one a field of the tool's params (no %s, $1, :name, {name}) —
  comments included: the driver substitutes a bind written in a comment too
- the outer query ends with LIMIT %(_row_limit)s, so the row cap holds inside PostgreSQL
"""

import re

import pytest
import sqlglot
from sqlglot import exp

from data_mcp.registry import ROW_LIMIT_KEY
from data_mcp.tools import ALL_TOOLS

# Column names that are never read. Extend with the real personal-data columns of your schema.
FORBIDDEN_COLUMNS = re.compile(
    r"(password|passwd|secret|token|api_key|private_key"
    r"|phone|mobile|email|address|postcode|zipcode|birth|resident_no|receiver_\w+|recipient_\w+)",
    re.IGNORECASE,
)
PLACEHOLDER = re.compile(r"%\((\w+)\)s")
OTHER_BINDS = [re.compile(p) for p in (r"%s", r"\$\d", r"(?<![:\w]):[a-z_]\w*", r"\{[a-z_]\w*\}")]
WRITES = (exp.Insert, exp.Update, exp.Delete, exp.Merge, exp.Create, exp.Drop, exp.Alter, exp.Command,
          exp.TruncateTable)

CASES = [(t.name, i, sql, t.query.params_model)
         for t in ALL_TOOLS for i, sql in enumerate(t.query.variants())]


def _parse(sql: str) -> list[exp.Expression]:
    return sqlglot.parse(PLACEHOLDER.sub("NULL", sql), read="postgres")


def problems(sql: str, fields: set[str]) -> list[str]:
    out = []
    statements = [s for s in _parse(sql) if s is not None]
    if len(statements) != 1 or not isinstance(statements[0], exp.Select):
        return ["SELECT 문 하나가 아님"]
    tree = statements[0]
    if any(tree.find_all(*WRITES)):
        out.append("쓰기·DDL 포함")
    if any(not isinstance(s.parent, exp.Count) for s in tree.find_all(exp.Star)):  # COUNT(*) is fine
        out.append("SELECT * 또는 t.*")
    out += [f"금지 컬럼 {c.name}" for c in tree.find_all(exp.Column) if FORBIDDEN_COLUMNS.fullmatch(c.name)]
    bare = PLACEHOLDER.sub("", re.sub(r"--[^\n]*", "", sql)).replace("::", "")
    out += [f"이름 없는 바인딩 {p.pattern}" for p in OTHER_BINDS if p.search(bare)]
    allowed = fields | {ROW_LIMIT_KEY} | {f"{f}_{s}" for f in fields for s in ("pattern", "patterns", "key_pattern")}
    out += [f"파라미터에 없는 바인딩 {b}" for b in set(PLACEHOLDER.findall(sql)) - allowed]
    if not re.search(r"LIMIT\s+%\(_row_limit\)s\s*;?\s*$", sql, re.IGNORECASE):
        out.append("바깥 쿼리가 LIMIT %(_row_limit)s로 끝나지 않음")
    return out


@pytest.mark.parametrize(("tool", "variant", "sql", "model"), CASES, ids=[f"{c[0]}-{c[1]}" for c in CASES])
def test_registered_sql_passes_the_guard(tool, variant, sql, model):
    assert problems(sql, set(model.model_fields)) == []


@pytest.mark.parametrize(("sql", "why"), [
    ("SELECT * FROM t LIMIT %(_row_limit)s", "SELECT *"),
    ("SELECT t.* FROM t LIMIT %(_row_limit)s", "SELECT *"),
    ("SELECT a.phone FROM a LIMIT %(_row_limit)s", "금지 컬럼"),
    ("SELECT a.id FROM a WHERE a.email = %(q)s LIMIT %(_row_limit)s", "금지 컬럼"),
    ("SELECT a.id FROM a WHERE a.x = %s LIMIT %(_row_limit)s", "이름 없는 바인딩"),
    ("SELECT a.id FROM a WHERE a.x = $1 LIMIT %(_row_limit)s", "이름 없는 바인딩"),
    ("SELECT a.id FROM a WHERE a.x = %(other)s LIMIT %(_row_limit)s", "파라미터에 없는"),
    ("SELECT a.id FROM a LIMIT 100", "LIMIT %(_row_limit)s"),
    ("DELETE FROM a", "SELECT 문 하나"),
    ("SELECT 1 LIMIT %(_row_limit)s; DROP TABLE a", "SELECT 문 하나"),
])
def test_guard_catches(sql, why):
    assert any(why in p for p in problems(sql, {"q"})), problems(sql, {"q"})
