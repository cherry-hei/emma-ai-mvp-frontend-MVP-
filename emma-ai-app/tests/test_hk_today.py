"""hk_today must report the Hong Kong calendar date, not the server's."""
from datetime import date, datetime, timezone
from unittest.mock import patch

from emma_core.services import _common
from emma_core.services._common import hk_today


def test_hk_today_uses_hong_kong_date():
    # 2026-12-27T16:30Z is 2026-12-28 00:30 in Hong Kong (UTC+8).
    fixed_utc = datetime(2026, 12, 27, 16, 30, tzinfo=timezone.utc)

    class FixedDateTime(datetime):
        @classmethod
        def now(cls, tz=None):
            return fixed_utc.astimezone(tz) if tz else fixed_utc.replace(tzinfo=None)

    with patch.object(_common, "datetime", FixedDateTime):
        assert hk_today() == date(2026, 12, 28)


def test_hk_today_returns_date():
    assert isinstance(hk_today(), date)
