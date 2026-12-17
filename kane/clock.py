"""One place for 'now', so tests and the end-to-end simulation can move time forward."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

_offset = timedelta(0)
_fixed: datetime | None = None


def now() -> datetime:
    if _fixed is not None:
        return _fixed
    return datetime.now(timezone.utc) + _offset


def set_now(dt: datetime | None) -> None:
    global _fixed
    _fixed = dt


def advance(**kw) -> None:
    global _fixed, _offset
    if _fixed is not None:
        _fixed = _fixed + timedelta(**kw)
    else:
        _offset += timedelta(**kw)
