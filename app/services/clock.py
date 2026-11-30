"""시각 보여 주기. SQLite 의 datetime('now') 기본값은 세계 표준시(UTC)라서 그대로 보이면 9시간 어긋난다.

앱이 파이썬으로 적는 시각(`2026-11-30T16:35:00`, T 가 있음)은 이미 이 PC 시각이고,
SQLite 기본값(`2026-11-30 07:35:00`, 띄어쓰기)은 UTC 라서 이 PC 시각으로 바꾼다.
"""

from __future__ import annotations

import re
from datetime import datetime, timezone

_SQLITE = re.compile(r"^\d{4}-\d\d-\d\d \d\d:\d\d(:\d\d)?$")


def local(s: str | None, fmt: str = "%Y-%m-%d %H:%M") -> str:
    t = _parse(s)
    return t.strftime(fmt) if t else str(s or "")


def _parse(s: str | None) -> datetime | None:
    if not s:
        return None
    s = str(s).strip()
    try:
        if _SQLITE.match(s):
            return datetime.fromisoformat(s).replace(tzinfo=timezone.utc).astimezone().replace(tzinfo=None)
        t = datetime.fromisoformat(s)
        return t.astimezone().replace(tzinfo=None) if t.tzinfo else t
    except ValueError:
        return None


def when(s: str | None, now: datetime | None = None) -> str:
    """「오늘 오후 4:35」·「어제 오전 9:02」·「11.28 오후 4:35」."""
    t = _parse(s)
    if t is None:
        return str(s or "")
    now = now or datetime.now()
    days = (now.date() - t.date()).days
    day = "오늘" if days == 0 else "어제" if days == 1 else f"{t.month}.{t.day:02d}" if t.year == now.year else f"{t.year}.{t.month}.{t.day:02d}"
    ampm = "오전" if t.hour < 12 else "오후"
    h = t.hour % 12 or 12
    return f"{day} {ampm} {h}:{t.minute:02d}"
