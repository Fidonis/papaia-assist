"""Events recognised in mail (FA-19): typed extracts of the reader.

The reader returns only kind, date and a bounded description; the reference
to the mail, the sender and the data class are set by code from the envelope,
so foreign content can never point an event at another mail.
"""

from __future__ import annotations

from app.core.attention import Event
from app.core.content import DataClass
from app.core.reader import ForeignText, ReaderResult


def _text(v: object) -> str:
    return v.text if isinstance(v, ForeignText) else str(v)


def events_from_reader(
    result: ReaderResult, *, ref: str, sender: str, data_class: DataClass
) -> list[Event]:
    if result.task != "extract_events":
        raise ValueError("expected events")
    out = []
    raw = result.fields.get("events", [])
    if not isinstance(raw, list):
        raise ValueError("expected a list of events")
    for e in raw:
        kind, when = _text(e["kind"]), _text(e["when"])[:10]
        what = _text(e.get("what", ""))
        out.append(
            Event(
                kind=kind,
                sender=sender,
                data_class=data_class,
                ref=ref,
                summary=f"{what} ({when})".strip(),
                proposal="",
            )
        )
    return out
