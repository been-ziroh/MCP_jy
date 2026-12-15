"""The example order scope follows Korean calendar dates."""

from datetime import date, datetime, timezone
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from data_mcp.tools.example.orders import spec


def test_end_date_alone_is_rejected():
    with pytest.raises(ValidationError, match="created_from"):
        spec.OrderParams.model_validate({"created_to": "2026-01-31"})


def test_open_end_uses_today_in_korea(monkeypatch):
    # The Korean date has advanced to Jan 2 while the UTC date is still Jan 1.
    instant = datetime(2026, 1, 1, 15, 30, tzinfo=timezone.utc)
    monkeypatch.setattr(spec, "datetime", SimpleNamespace(now=lambda tz: instant.astimezone(tz)))
    params = spec.OrderParams.model_validate({"created_from": "2026-01-01"})
    period = params.date_range()
    assert period.start == date(2026, 1, 1)
    assert period.end == date(2026, 1, 2)


def test_explicit_end_is_preserved():
    params = spec.OrderParams.model_validate({"created_from": "2026-01-01", "created_to": "2026-03-31"})
    period = params.date_range()
    assert period.end == date(2026, 3, 31)
    assert not period.too_long()
