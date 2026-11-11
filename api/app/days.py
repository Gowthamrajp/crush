"""Day math. Every member lives on their own local day.

A record made on a member's local date D is visible on D (today) and D+1 (yesterday),
and expires at the start of D+2 in that member's time zone.
"""

from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone
from functools import lru_cache
from zoneinfo import ZoneInfo, available_timezones

UTC = timezone.utc
QUIET_START = 22  # no pushes from 22:00
QUIET_END = 7  # until 07:00, recipient's local time


@lru_cache(maxsize=1)
def _zone_names() -> frozenset[str]:
    return frozenset(available_timezones())


def is_valid_timezone(name: str) -> bool:
    return name in _zone_names()


@lru_cache(maxsize=1024)
def zone(name: str) -> ZoneInfo:
    return ZoneInfo(name)


def now() -> datetime:
    return datetime.now(UTC)


def local_now(tz: str, at: datetime | None = None) -> datetime:
    return (at or now()).astimezone(zone(tz))


def today(tz: str, at: datetime | None = None) -> date:
    return local_now(tz, at).date()


def start_of(day: date, tz: str) -> datetime:
    return datetime.combine(day, time.min, tzinfo=zone(tz)).astimezone(UTC)


def day_ends_at(day: date, tz: str) -> datetime:
    return start_of(day + timedelta(days=1), tz)


def expires_at(day: date, tz: str) -> datetime:
    return start_of(day + timedelta(days=2), tz)


def parse_hhmm(value: str) -> time:
    hours, minutes = value.split(":")
    return time(int(hours), int(minutes))


def at_local_time(day: date, hhmm: str, tz: str) -> datetime:
    return datetime.combine(day, parse_hhmm(hhmm), tzinfo=zone(tz)).astimezone(UTC)


def in_quiet_hours(tz: str, at: datetime | None = None) -> bool:
    hour = local_now(tz, at).hour
    return hour >= QUIET_START or hour < QUIET_END


def iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z")
