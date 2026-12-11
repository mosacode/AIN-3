"""Local time helpers (the daily job and call log use the configured time zone)."""

from datetime import datetime, timedelta, timezone

from . import config

try:
    from zoneinfo import ZoneInfo

    _TZ = ZoneInfo(config.TZ_NAME)
except Exception:  # tzdata missing: fall back to Iran standard offset
    _TZ = timezone(timedelta(hours=3, minutes=30))


def now() -> datetime:
    return datetime.now(_TZ)


def iso(moment: datetime | None = None) -> str:
    return (moment or now()).isoformat(timespec="seconds")


def day(moment: datetime | None = None) -> str:
    return (moment or now()).strftime("%Y-%m-%d")


def daily_time() -> tuple[int, int]:
    hour, minute = config.DAILY_CALL_TIME.split(":")
    return int(hour), int(minute)
