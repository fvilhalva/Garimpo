"""Quando cada job deve rodar. Baseia-se no último sucesso, não em horários perdidos."""

from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

RETRY_AFTER = timedelta(minutes=30)


def _can_retry(now: datetime, last_attempt: datetime | None, retry: timedelta) -> bool:
    return last_attempt is None or now - last_attempt >= retry


def interval_due(
    now: datetime,
    last_success: datetime | None,
    last_attempt: datetime | None,
    interval: timedelta,
) -> bool:
    expired = last_success is None or now - last_success >= interval
    return expired and _can_retry(now, last_attempt, RETRY_AFTER)


def daily_due(
    now: datetime,
    last_success: datetime | None,
    last_attempt: datetime | None,
    at: time,
    timezone: ZoneInfo,
) -> bool:
    local = now.astimezone(timezone)
    scheduled = datetime.combine(local.date(), at, timezone)
    pending = local >= scheduled and (last_success is None or last_success < scheduled)
    return pending and _can_retry(now, last_attempt, timedelta(minutes=5))
