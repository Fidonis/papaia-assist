"""Rules for mail, decided by code (FA-10, FA-13, FA-14, FA-16, FA-17).

Follows the mail trigger rules of the Flow specification (SE-41): only the
topmost `Authentication-Results` header counts, and only when it comes from
the own mail server; a sender is internal only with `dmarc=pass`. Replies
never go to addresses that appear only in the text. Automatic mail gets no
reply; replies are limited per thread and per sender and are themselves
marked as automatic. Attachments stay closed unless switched on.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from email.message import EmailMessage, Message
from email.utils import getaddresses, parseaddr

_DAY = 86400.0
_AUTO_SENDERS = re.compile(r"^(?:mailer-daemon|postmaster|no-?reply|do-?not-?reply)@", re.I)
_ARCHIVE = re.compile(r"\.(?:zip|7z|rar|tar|gz|tgz|bz2|xz|cab|iso|jar)$", re.I)
_ARCHIVE_TYPES = ("zip", "compressed", "x-tar", "x-rar", "gzip", "x-bzip", "java-archive")


def _addresses(msg: Message, headers: Iterable[str]) -> set[str]:
    values = [v for h in headers for v in (msg.get_all(h) or [])]
    return {a.lower() for _, a in getaddresses([str(v) for v in values]) if "@" in a}


def sender_is_internal(msg: Message, *, authserv_id: str, domains: frozenset[str]) -> bool:
    headers = msg.get_all("Authentication-Results") or []
    if not headers:
        return False
    top = str(headers[0])  # topmost header, added last by the own server
    server, _, rest = top.partition(";")
    if server.strip().lower() != authserv_id.lower():
        return False
    m = re.search(r"\bdmarc=(\w+)(?:[^;]*?header\.from=([\w.-]+))?", rest, re.I)
    if not m or m[1].lower() != "pass":
        return False
    sender = parseaddr(str(msg.get("From", "")))[1].lower()
    domain = sender.rpartition("@")[2]
    if m[2] and m[2].lower() != domain:
        return False
    return domain in domains


def is_automatic(msg: Message) -> bool:
    auto = str(msg.get("Auto-Submitted", "no")).strip().lower()
    if auto != "no":
        return True
    if str(msg.get("Precedence", "")).strip().lower() in ("bulk", "list", "junk"):
        return True
    if msg.get("List-Id") or msg.get("List-Unsubscribe") or msg.get("X-Auto-Response-Suppress"):
        return True
    if str(msg.get("Return-Path", "")).strip() == "<>":
        return True
    if msg.get_content_type() == "multipart/report":
        return True
    sender = parseaddr(str(msg.get("From", "")))[1]
    return bool(_AUTO_SENDERS.match(sender))


@dataclass
class ReplyGuard:
    """Loop protection: no reply to automatic mail, limits per thread and sender."""

    own: str
    per_thread: int = 1
    per_sender: int = 5
    _sent: list[tuple[float, str, str]] = field(default_factory=list)

    def reply_to(self, msg: Message, *, thread: str, now: float) -> EmailMessage | None:
        sender = parseaddr(str(msg.get("From", "")))[1].lower()
        if not sender or sender == self.own.lower() or is_automatic(msg):
            return None
        recent = [s for s in self._sent if s[0] > now - _DAY]
        if sum(1 for _, t, _ in recent if t == thread) >= self.per_thread:
            return None
        if sum(1 for _, _, s in recent if s == sender) >= self.per_sender:
            return None
        self._sent.append((now, thread, sender))
        reply = EmailMessage()
        reply["From"], reply["To"] = self.own, sender
        reply["Subject"] = "Re: " + str(msg.get("Subject", ""))
        reply["Auto-Submitted"] = "auto-replied"
        if msg.get("Message-ID"):
            reply["In-Reply-To"] = str(msg["Message-ID"])
        return reply


def thread_addresses(thread: Sequence[Message]) -> set[str]:
    """Addresses from the headers of the thread, never from the text.

    A `Reply-To` counts only within the domain of the message's sender, so a
    sender cannot redirect replies to a foreign domain (narrower reading).
    """
    out: set[str] = set()
    for m in thread:
        out |= _addresses(m, ("From", "To", "Cc", "Sender"))
        domain = parseaddr(str(m.get("From", "")))[1].lower().rpartition("@")[2]
        out |= {a for a in _addresses(m, ("Reply-To",)) if a.rpartition("@")[2] == domain}
    return out


def build_draft_recipients(
    thread: Sequence[Message], proposed: Iterable[str], *, own: str
) -> list[str]:
    """Keep only addresses from the headers of the thread (FA-13, FA-14)."""
    allowed = thread_addresses(thread) - {own.lower()}
    out: list[str] = []
    for a in proposed:
        addr = parseaddr(a)[1].lower()
        if addr in allowed and addr not in out:
            out.append(addr)
    return out


def may_act_in_copy(
    thread: Sequence[Message],
    *,
    own: str,
    principal: str,
    authserv_id: str,
    domains: frozenset[str],
) -> bool:
    """In copy, act only when the principal, authenticated, addressed the assistant."""
    for m in thread:
        sender = parseaddr(str(m.get("From", "")))[1].lower()
        if sender != principal.lower():
            continue
        if not sender_is_internal(m, authserv_id=authserv_id, domains=domains):
            continue
        if own.lower() in _addresses(m, ("To",)):
            return True
    return False


@dataclass(frozen=True)
class AttachmentPolicy:
    enabled: bool = False
    allowed: tuple[str, ...] = ()
    scan: Callable[[bytes], bool] | None = None

    def may_open(self, content_type: str, filename: str, data: bytes) -> bool:
        if not self.enabled or self.scan is None:
            return False
        ctype = content_type.lower()
        if _ARCHIVE.search(filename) or any(t in ctype for t in _ARCHIVE_TYPES):
            return False
        if ctype not in self.allowed:
            return False
        try:
            return self.scan(data) is True
        except Exception:  # noqa: BLE001 - a failing scanner blocks
            return False
