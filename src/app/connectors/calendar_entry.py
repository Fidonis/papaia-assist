"""A calendar entry as the assistant may see it (FA-20, DS-04)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime


@dataclass(frozen=True)
class CalendarEntry:
    start: datetime
    end: datetime
    title: str | None  # None when the entry may only be read as busy
    busy_only: bool
