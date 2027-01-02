from datetime import UTC, datetime, time, timedelta
from zoneinfo import ZoneInfo

from garimpo.application.schedule import daily_due, interval_due

TZ = ZoneInfo("America/Campo_Grande")  # UTC-4
EIGHT = time(8)


def test_days_off_cause_a_single_run() -> None:
    now = datetime(2027, 1, 10, 15, tzinfo=UTC)
    three_days_ago = now - timedelta(days=3)
    interval = timedelta(hours=6)
    assert interval_due(now, three_days_ago, three_days_ago, interval)
    assert not interval_due(now + timedelta(minutes=1), now, now, interval)
    assert daily_due(now, three_days_ago, three_days_ago, EIGHT, TZ)
    assert not daily_due(now + timedelta(minutes=1), now, now, EIGHT, TZ)


def test_failure_waits_before_retrying() -> None:
    now = datetime(2027, 1, 10, 15, tzinfo=UTC)
    interval = timedelta(hours=6)
    assert not interval_due(now, None, now - timedelta(minutes=10), interval)
    assert interval_due(now, None, now - timedelta(minutes=31), interval)


def test_digest_waits_for_local_time() -> None:
    before = datetime(2027, 1, 10, 11, 59, tzinfo=UTC)
    assert not daily_due(before, None, None, EIGHT, TZ)
    assert daily_due(before + timedelta(minutes=1), None, None, EIGHT, TZ)
