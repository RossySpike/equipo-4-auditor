"""Single source of truth for the contract clock (UTC-04:00)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

APP_TZ = timezone(timedelta(hours=-4))


def now_app() -> datetime:
    """Return the current contract time with a fixed ``-04:00`` offset."""

    return datetime.now(APP_TZ)
