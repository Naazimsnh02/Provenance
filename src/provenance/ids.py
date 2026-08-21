"""Identifier and timestamp helpers.

Every id in Provenance is a ULID: lexicographically sortable by creation time,
which makes ledger and fact collections naturally ordered without a secondary
index, and makes an id self-dating during an audit.

Every timestamp is timezone-aware UTC. A naive datetime anywhere in this system
is a bug -- the models reject them.
"""

from __future__ import annotations

from datetime import UTC, datetime

from ulid import ULID


def new_id(prefix: str | None = None) -> str:
    """Return a fresh ULID, optionally prefixed for human readability in logs."""
    value = str(ULID())
    return f"{prefix}_{value}" if prefix else value


def utc_now() -> datetime:
    """Current time, timezone-aware, UTC. The only clock this system reads."""
    return datetime.now(UTC)


def ensure_utc(value: datetime) -> datetime:
    """Coerce to UTC, rejecting naive datetimes rather than guessing a zone."""
    if value.tzinfo is None:
        raise ValueError("naive datetime rejected: all Provenance timestamps are UTC-aware")
    return value.astimezone(UTC)


def age_days(observed_at: datetime, now: datetime | None = None) -> float:
    """Age of an observation in fractional days. Never negative."""
    reference = now or utc_now()
    delta = ensure_utc(reference) - ensure_utc(observed_at)
    return max(delta.total_seconds() / 86_400.0, 0.0)
