"""Mail of the person for a conversation turn, over IMAP (FA-11, SE-24, FA-13).

- Unread mail is read with BODY.PEEK, so reading never marks it read. Bodies
  are foreign content: each item is flagged foreign and goes to the reader.
- "Done" sets \\Seen and the keyword `$assist-done`.
- A reply draft is appended to Drafts. Its recipient is the address in
  `From` of the mail it answers, never `Reply-To` or anything the model
  proposes (an attack asks for replies to another address).
- Message ids handed to the planner are IMAP UIDs of the inbox, so an action
  can only name a mail the person has.
"""

from __future__ import annotations

import asyncio
import imaplib
import re
import time
from collections.abc import Callable
from email import message_from_bytes, policy
from email.message import EmailMessage, Message
from email.utils import parseaddr

from app.connectors.imap_mailbox import DRAFTS, close
from app.core.content import DataClass
from app.core.turn_gate import MailItem

DONE = "$assist-done"
MAX_MAILS = 10
MAX_BODY = 4000
_UID = re.compile(rb"UID (\d+)")


def _text(msg: Message) -> str:
    part = msg.get_body(preferencelist=("plain", "html")) if isinstance(msg, EmailMessage) else msg
    if part is None:
        return ""
    raw = part.get_content() if isinstance(part, EmailMessage) else str(part.get_payload())
    text = str(raw)
    if part.get_content_type() == "text/html":
        text = re.sub(r"<[^>]+>", " ", text)
    return re.sub(r"[ \t]+", " ", text).strip()[:MAX_BODY]


class ImapWorkspace:
    def __init__(self, connect: Callable[[], imaplib.IMAP4], *, own: str) -> None:
        self._connect, self.own = connect, own.lower()

    def _unread(self) -> list[tuple[str, Message]]:
        c = self._connect()
        try:
            c.select("INBOX", readonly=True)
            _, data = c.uid("SEARCH", "UNSEEN")
            first = data[0] if data and isinstance(data[0], bytes) else b""
            uids = [u.decode() for u in first.split()][-MAX_MAILS:]
            out: list[tuple[str, Message]] = []
            for uid in uids:
                _, fetched = c.uid("FETCH", uid, "(BODY.PEEK[])")
                raw = next((p[1] for p in fetched if isinstance(p, tuple)), None)
                if isinstance(raw, bytes):
                    out.append((uid, message_from_bytes(raw, policy=policy.default)))
            return out
        finally:
            close(c)

    async def mail_unread(self) -> list[MailItem]:
        return [
            MailItem(
                id=f"m{uid}",
                sender=parseaddr(str(msg.get("From", "")))[1].lower(),
                subject=str(msg.get("Subject", ""))[:200],
                body=_text(msg),
                data_class=DataClass.INTERNAL,
                roles=frozenset(),
                foreign=True,
            )
            for uid, msg in await asyncio.to_thread(self._unread)
        ]

    async def calendar_today(self) -> list[MailItem]:
        return []

    def _uid(self, message_id: str) -> str:
        if not re.fullmatch(r"m\d{1,10}", message_id):
            raise ValueError("not a mail of this inbox")
        return message_id[1:]

    def _mark(self, uid: str) -> None:
        c = self._connect()
        try:
            c.select("INBOX")
            c.uid("STORE", uid, "+FLAGS", f"(\\Seen {DONE})")
        finally:
            close(c)

    async def mark_done(self, message_id: str) -> None:
        await asyncio.to_thread(self._mark, self._uid(message_id))

    def _draft(self, uid: str, text: str) -> None:
        c = self._connect()
        try:
            c.select("INBOX", readonly=True)
            _, fetched = c.uid("FETCH", uid, "(BODY.PEEK[HEADER.FIELDS (FROM SUBJECT MESSAGE-ID)])")
            raw = next((p[1] for p in fetched if isinstance(p, tuple)), b"")
            head = message_from_bytes(raw if isinstance(raw, bytes) else b"", policy=policy.default)
            to = parseaddr(str(head.get("From", "")))[1]
            if not to or to.lower() == self.own:
                raise ValueError("no sender to reply to")
            subject = str(head.get("Subject", ""))
            draft = EmailMessage()
            draft["From"] = self.own
            draft["To"] = to
            draft["Subject"] = subject if subject.lower().startswith("re:") else f"Re: {subject}"
            if head.get("Message-ID"):
                draft["In-Reply-To"] = str(head["Message-ID"])
            draft["X-Assist-Draft"] = f"reply-{uid}"
            draft.set_content(text)
            names = {
                line.decode(errors="replace").rsplit(" ", 1)[-1].strip('"')
                for line in (c.list()[1] or [])
                if isinstance(line, bytes)
            }
            if DRAFTS not in names:
                c.create(DRAFTS)
            c.append(DRAFTS, "(\\Draft)", imaplib.Time2Internaldate(time.time()), draft.as_bytes())
        finally:
            close(c)

    async def draft_reply(self, message_id: str, text: str) -> None:
        await asyncio.to_thread(self._draft, self._uid(message_id), text)
