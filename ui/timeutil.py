"""Small date and schedule helpers used by the window and dialogs."""

from __future__ import annotations

from datetime import datetime, timedelta


def fmt_date(iso_value: str) -> str:
    try:
        return datetime.fromisoformat(iso_value).strftime("%d.%m.%Y %H:%M")
    except (TypeError, ValueError):
        return iso_value or "—"


def parse_iso(value: str) -> datetime | None:
    try:
        return datetime.fromisoformat(str(value))
    except (TypeError, ValueError):
        return None


def iso_now(value: datetime | None = None) -> str:
    return (value or datetime.now()).isoformat(timespec="seconds")


def parse_hhmm(value: str, fallback: tuple[int, int] = (4, 0)) -> tuple[int, int]:
    try:
        parts = str(value).strip().replace(".", ":").split(":")
        hours = int(parts[0])
        minutes = int(parts[1]) if len(parts) > 1 else 0
    except (TypeError, ValueError, IndexError):
        return fallback
    if 0 <= hours < 24 and 0 <= minutes < 60:
        return hours, minutes
    return fallback


def human_delta(delta: timedelta) -> str:
    seconds = max(0, int(delta.total_seconds()))
    if seconds < 3600:
        return f"через {max(1, seconds // 60)} мин"
    if seconds < 86400:
        return f"через {seconds // 3600} ч"
    return f"через {seconds // 86400} дн"
