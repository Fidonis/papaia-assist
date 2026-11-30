"""IMAP adapter for the own area (FA-11, SE-24).

Reads the mailbox into a `MailboxState` keyed by Message-ID and carries
checked steps into the mailbox: flags with STORE, categories as keywords
`$assist-<slug>`, moves with UID MOVE (servers without MOVE are refused,
because the fallback would delete), drafts with APPEND to the drafts folder,
marked with `X-Assist-Draft`. The only removal ever issued is that of a draft
this adapter created, when the person undoes it.
"""

from __future__ import annotations

import imaplib
import re
import time
from collections.abc import Callable
from email import message_from_bytes
from email.message import EmailMessage

from app.connectors.drafts import DRAFT_SUBJECT
from app.core.own_area import MailboxState, OwnAreaError, Step

KEYWORD_PREFIX = "$assist-"
DRAFTS = "Drafts"
_LIST = re.compile(rb'\((?P<flags>[^)]*)\) "(?P<sep>[^"]*)" "?(?P<name>[^"]*)"?')


def close(c: imaplib.IMAP4) -> None:
    """Log out; some servers drop the line before the tagged reply."""
    try:
        c.logout()
    except (imaplib.IMAP4.abort, OSError):
        c.shutdown()


def keyword(category: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", category.lower()).strip("-")[:40]
    return KEYWORD_PREFIX + slug


class ImapMailbox:
    def __init__(self, connect: Callable[[], imaplib.IMAP4]) -> None:
        self._connect = connect
        self._where: dict[str, tuple[str, str]] = {}  # message id -> (folder, uid)
        self._categories: dict[str, str] = {}  # keyword -> category

    def _session(self) -> imaplib.IMAP4:
        c = self._connect()
        if "MOVE" not in c.capabilities:
            close(c)
            raise OwnAreaError("server cannot move without deleting", "ASSIST-OWN-AREA-KIND")
        return c

    def folders(self, c: imaplib.IMAP4) -> tuple[set[str], dict[str, str]]:
        _, data = c.list()
        names, special = set(), {}
        for raw in data:
            m = _LIST.match(raw if isinstance(raw, bytes) else b"")
            if not m:
                continue
            name = m["name"].decode()
            names.add(name)
            for flag in m["flags"].decode().split():
                if flag in ("\\Trash", "\\Archive", "\\Junk", "\\Sent", "\\All", "\\Drafts"):
                    special[name] = flag
        return names, special

    def snapshot(self) -> MailboxState:
        c = self._session()
        try:
            names, special = self.folders(c)
            state = MailboxState(folders=names, special_use=special, messages={})
            self._where.clear()
            for folder in sorted(names):
                c.select(f'"{folder}"', readonly=True)
                _, data = c.uid(
                    "FETCH", "1:*", "(FLAGS BODY.PEEK[HEADER.FIELDS (MESSAGE-ID X-ASSIST-DRAFT)])"
                )
                for uid, flags, mid, draft in _parse_fetch(data):
                    if folder == DRAFTS and draft:
                        state.drafts.add(draft)
                        continue
                    state.messages[mid] = folder
                    self._where[mid] = (folder, uid)
                    fl = {f for f in flags if f in ("\\Flagged", "\\Seen")}
                    if fl:
                        state.flags[mid] = fl
                    cats = {
                        self._categories.get(f, f) for f in flags if f.startswith(KEYWORD_PREFIX)
                    }
                    if cats:
                        state.categories[mid] = cats
            return state
        finally:
            close(c)

    def __call__(self, step: Step) -> None:
        """Carry one checked step into the mailbox."""
        if step.kind == "noop":
            return
        c = self._session()
        try:
            if step.kind in ("draft", "undraft"):
                self._draft(c, step)
                return
            folder, uid = self._where[step.message]
            c.select(f'"{folder}"')
            if step.kind in ("flag", "unflag", "_unset\\Flagged", "seen", "_unset\\Seen"):
                name = "\\Seen" if "Seen" in step.kind else "\\Flagged"
                op = "+FLAGS" if step.kind in ("flag", "seen") else "-FLAGS"
                _ok(c.uid("STORE", uid, op, f"({name})"))
            elif step.kind in ("category", "uncategory"):
                kw = keyword(step.value)
                self._categories[kw] = step.value
                op = "+FLAGS" if step.kind == "category" else "-FLAGS"
                _ok(c.uid("STORE", uid, op, f"({kw})"))
            elif step.kind in ("move", "_restore"):
                typ, data = c.uid("MOVE", uid, f'"{step.folder}"')
                _ok((typ, data))
                new_uid = _copyuid(c, data) or uid
                self._where[step.message] = (step.folder, new_uid)
            else:
                raise OwnAreaError(f"no IMAP mapping for {step.kind}", "ASSIST-OWN-AREA-KIND")
        finally:
            close(c)

    def _draft(self, c: imaplib.IMAP4, step: Step) -> None:
        if step.kind == "draft":
            msg = EmailMessage()
            msg["X-Assist-Draft"] = step.value
            msg["Subject"] = DRAFT_SUBJECT
            msg["In-Reply-To"] = step.message
            msg.set_content("")
            if DRAFTS not in self.folders(c)[0]:
                _ok(c.create(DRAFTS))
            _ok(
                c.append(
                    DRAFTS, "(\\Draft)", imaplib.Time2Internaldate(time.time()), msg.as_bytes()
                )
            )
            return
        c.select(DRAFTS)
        _, data = c.uid("SEARCH", "HEADER", "X-Assist-Draft", step.value)
        uids = data[0].split() if data and data[0] else []
        for uid in uids:  # only the draft this adapter created
            _ok(c.uid("STORE", uid.decode(), "+FLAGS", "(\\Deleted)"))
        if uids:
            _ok(c.uid("EXPUNGE", b",".join(uids).decode()))


def _ok(result: tuple[str, object]) -> None:
    if result[0] != "OK":
        raise OwnAreaError("mailbox refused the step", "ASSIST-OWN-AREA-KIND")


def _copyuid(c: imaplib.IMAP4, data: object) -> str | None:
    for _, resp in [("", r) for r in (c.untagged_responses.get("OK") or [])]:
        m = re.search(rb"COPYUID \d+ \S+ (\d+)", resp if isinstance(resp, bytes) else b"")
        if m:
            c.untagged_responses.pop("OK", None)
            return m[1].decode()
    m = re.search(rb"COPYUID \d+ \S+ (\d+)", repr(data).encode())
    return m[1].decode() if m else None


def _parse_fetch(data: list[object]) -> list[tuple[str, set[str], str, str]]:
    out = []
    for item in data:
        if not isinstance(item, tuple):
            continue
        meta, header = item[0], item[1]
        uid = re.search(rb"UID (\d+)", meta)
        flags = re.search(rb"FLAGS \(([^)]*)\)", meta)
        h = message_from_bytes(header)
        mid = str(h.get("Message-ID", "")).strip()
        draft = str(h.get("X-Assist-Draft", "")).strip()
        if uid and (mid or draft):
            out.append(
                (uid[1].decode(), set(flags[1].decode().split()) if flags else set(), mid, draft)
            )
    return out
