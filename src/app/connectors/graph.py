"""Microsoft Graph with delegated rights: mailbox steps and calendar view (FA-11, FA-20).

Checked against a stand-in of the documented API, not against a live tenant.
Well-known folders for deleted items, archive, junk and sent items are marked
as special, so the own area never moves mail there. The only DELETE ever sent
removes a draft this adapter created, when the person undoes it.
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import UTC, datetime
from typing import Any

import httpx

from app.connectors.calendar_entry import CalendarEntry
from app.connectors.drafts import DRAFT_SUBJECT
from app.core.own_area import MailboxState, OwnAreaError, Step

_SPECIAL = {
    "deleteditems": "\\Trash",
    "archive": "\\Archive",
    "junkemail": "\\Junk",
    "sentitems": "\\Sent",
    "drafts": "\\Drafts",
}


def _ok(r: httpx.Response) -> dict[str, Any]:
    if r.status_code >= 400:  # noqa: PLR2004
        raise OwnAreaError("mailbox refused the step", "ASSIST-OWN-AREA-KIND")
    return dict(r.json()) if r.content else {}


class GraphMailbox:
    def __init__(self, client: httpx.Client) -> None:
        self.client = client
        self._folder_ids: dict[str, str] = {}
        self._drafts: dict[str, str] = {}  # our draft id -> graph id
        self._cats: dict[str, set[str]] = {}  # categories as last read or written

    def snapshot(self) -> MailboxState:
        folders = _ok(self.client.get("/me/mailFolders"))["value"]
        state = MailboxState(folders=set(), special_use={}, messages={})
        for f in folders:
            name = f["displayName"]
            self._folder_ids[name] = f["id"]
            state.folders.add(name)
            if f.get("wellKnownName") in _SPECIAL:
                state.special_use[name] = _SPECIAL[f["wellKnownName"]]
            if f.get("wellKnownName") in ("drafts", "deleteditems", "junkemail"):
                continue
            for m in _ok(self.client.get(f"/me/mailFolders/{f['id']}/messages"))["value"]:
                if m.get("isDraft"):
                    continue
                state.messages[m["id"]] = name
                if m.get("flag", {}).get("flagStatus") == "flagged":
                    state.flags[m["id"]] = {"\\Flagged"}
                self._cats[m["id"]] = set(m.get("categories") or [])
                if m.get("categories"):
                    state.categories[m["id"]] = set(m["categories"])
        return state

    def __call__(self, step: Step) -> None:
        mid = step.message
        if step.kind == "noop":
            return
        if step.kind in ("flag", "unflag", "_unset\\Flagged"):
            status = "flagged" if step.kind == "flag" else "notFlagged"
            _ok(self.client.patch(f"/me/messages/{mid}", json={"flag": {"flagStatus": status}}))
        elif step.kind in ("category", "uncategory"):
            cats = set(self._cats.get(mid, set()))
            cats = cats | {step.value} if step.kind == "category" else cats - {step.value}
            _ok(self.client.patch(f"/me/messages/{mid}", json={"categories": sorted(cats)}))
            self._cats[mid] = cats
        elif step.kind in ("move", "_restore"):
            _ok(
                self.client.post(
                    f"/me/messages/{mid}/move",
                    json={"destinationId": self._folder_ids[step.folder]},
                )
            )
        elif step.kind == "draft":
            created = _ok(
                self.client.post(
                    "/me/messages",
                    json={
                        "subject": DRAFT_SUBJECT,
                        "internetMessageHeaders": [{"name": "X-Assist-Draft", "value": step.value}],
                    },
                )
            )
            self._drafts[step.value] = created["id"]
        elif step.kind == "undraft":
            gid = self._drafts.pop(step.value, None)
            if gid is not None:
                r = self.client.delete(f"/me/messages/{gid}")
                if r.status_code >= 400:  # noqa: PLR2004
                    raise OwnAreaError("draft not removed", "ASSIST-OWN-AREA-KIND")
        else:
            raise OwnAreaError(f"no Graph mapping for {step.kind}", "ASSIST-OWN-AREA-KIND")


class GraphCalendar:
    def __init__(self, client: httpx.Client, *, excluded_categories: Iterable[str] = ()) -> None:
        self.client = client
        self.excluded = set(excluded_categories)

    def entries(self, start: datetime, end: datetime) -> list[CalendarEntry]:
        r = _ok(
            self.client.get(
                "/me/calendarView",
                params={"startDateTime": start.isoformat(), "endDateTime": end.isoformat()},
                headers={"Prefer": 'outlook.timezone="UTC"'},
            )
        )
        out = []
        for e in r["value"]:
            s = datetime.fromisoformat(e["start"]["dateTime"][:19]).replace(tzinfo=UTC)
            t = datetime.fromisoformat(e["end"]["dateTime"][:19]).replace(tzinfo=UTC)
            private = e.get("sensitivity") in ("private", "confidential") or bool(
                self.excluded & set(e.get("categories") or [])
            )
            out.append(CalendarEntry(s, t, None if private else e.get("subject"), private))
        return out
