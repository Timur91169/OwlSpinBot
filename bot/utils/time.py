"""Работа со временем: единый UTC-формат хранения и человекочитаемый вывод."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

UTC = timezone.utc


def now() -> datetime:
    """Текущее время в UTC."""
    return datetime.now(UTC)


def to_db(value: datetime) -> str:
    """Сериализует дату для хранения в SQLite (ISO 8601, UTC)."""
    return value.astimezone(UTC).isoformat(timespec="seconds")


def parse_dt(value: str | None) -> datetime | None:
    """Парсит дату из базы данных."""
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def format_dt(value: datetime | None) -> str:
    """Формат даты для сообщений: `03.12.2026 18:40`."""
    if value is None:
        return "—"
    return value.astimezone(UTC).strftime("%d.%m.%Y %H:%M")


def format_date(value: datetime | None) -> str:
    if value is None:
        return "—"
    return value.astimezone(UTC).strftime("%d.%m.%Y")


def humanize_delta(delta: timedelta) -> str:
    """`2 ч 15 мин`, `45 сек` и т.п."""
    seconds = int(delta.total_seconds())
    if seconds <= 0:
        return "0 сек"
    hours, remainder = divmod(seconds, 3600)
    minutes, secs = divmod(remainder, 60)
    if hours:
        return f"{hours} ч {minutes:02d} мин"
    if minutes:
        return f"{minutes} мин"
    return f"{secs} сек"


def seconds_since(moment: datetime) -> float:
    return (now() - moment).total_seconds()
