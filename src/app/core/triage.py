"""Classification as a chain of rules and model (FA-12, FA-18, DS-04; ADR 0008).

Facts the system knows are not left to the model: a sender is `internal` only
when linked to a person of the organisation and authenticated (dmarc=pass on
the own server); list headers make a mail a newsletter; information and
newsletters are of low urgency unless the model says high. The person's own
structured rules come last and win. Excluded senders and folders are never
classified, so they reach no log and no overview.

Corrections are one sentence each; three equal corrections for one sender
lead to a rule proposal that only the person can confirm.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from email.message import Message
from email.utils import parseaddr

from app.core.mail_rules import sender_is_internal
from app.core.reader import ForeignText, ReaderResult

PROPOSAL_AFTER = 3
_MATCH_DE = {"from": "vom Absender", "domain": "von der Domain", "subject": "mit Betreff"}
_MATCH_EN = {"from": "from the sender", "domain": "from the domain", "subject": "with subject"}
_FIELD_DE = {"kind": "Art", "urgency": "Dringlichkeit", "category": "Kategorie", "folder": "Ordner"}
_FIELD_EN = {"kind": "kind", "urgency": "urgency", "category": "category", "folder": "folder"}


@dataclass(frozen=True)
class Rule:
    match: str  # from | domain | subject
    value: str
    field: str  # kind | urgency | category | folder
    set_to: str

    def applies(self, sender: str, subject: str) -> bool:
        v = self.value.lower()
        if self.match == "from":
            return sender == v
        if self.match == "domain":
            return sender.rpartition("@")[2] == v
        return v in subject.lower()

    def describe(self, lang: str) -> str:
        if lang == "de":
            return (
                f"Mails {_MATCH_DE[self.match]} {self.value}: "
                f"{_FIELD_DE[self.field]} „{self.set_to}“"
            )
        return f'Mail {_MATCH_EN[self.match]} {self.value}: {_FIELD_EN[self.field]} "{self.set_to}"'


def _plain(v: object) -> str:
    return v.text if isinstance(v, ForeignText) else str(v)


def rule_from_reader(result: ReaderResult) -> Rule:
    if result.task != "rule_from_text":
        raise ValueError("not a rule")
    f = result.fields
    return Rule(
        _plain(f["match"]), _plain(f["value"]).lower(), _plain(f["field"]), _plain(f["set_to"])
    )


@dataclass
class PersonRules:
    person: str
    excluded_senders: set[str] = field(default_factory=set)
    excluded_folders: set[str] = field(default_factory=set)
    _rules: list[Rule] = field(default_factory=list)

    def confirm(self, rule: Rule, *, by: str) -> None:
        if by != self.person:
            raise PermissionError("only the person confirms a rule")
        if rule not in self._rules:
            self._rules.append(rule)

    def remove(self, rule: Rule, *, by: str) -> None:
        if by != self.person:
            raise PermissionError("only the person removes a rule")
        self._rules.remove(rule)

    def all(self) -> list[Rule]:
        return list(self._rules)

    def excluded(self, sender: str, folder: str | None) -> bool:
        return sender in {s.lower() for s in self.excluded_senders} or (
            folder is not None and folder in self.excluded_folders
        )


@dataclass(frozen=True)
class TriageContext:
    authserv_id: str
    domains: frozenset[str]
    known_people: frozenset[str]
    rules: PersonRules
    awaiting_threads: frozenset[str] = frozenset()


@dataclass(frozen=True)
class Classification:
    kind: str
    urgency: str
    waits_on_me: bool
    i_wait: bool
    reason: str
    categories: tuple[str, ...] = ()
    folder: str | None = None
    decided_by: tuple[str, ...] = ()


def is_excluded(msg: Message, ctx: TriageContext, folder: str | None = None) -> bool:
    sender = parseaddr(str(msg.get("From", "")))[1].lower()
    return ctx.rules.excluded(sender, folder)


def classify(
    msg: Message,
    model: ReaderResult,
    ctx: TriageContext,
    *,
    folder: str | None = None,
    thread: str | None = None,
) -> Classification | None:
    """Combine the reader's typed result with the rules; None if excluded (DS-04)."""
    if is_excluded(msg, ctx, folder):
        return None
    if model.task != "classify_mail":
        raise ValueError("expected a classification")
    f = model.fields
    kind, urgency = _plain(f["kind"]), _plain(f["urgency"])
    waits = bool(f["waits_on_me"])
    reason = " ".join(_plain(f["reason"]).split())[:200] or "-"
    decided = ["model"]
    sender = parseaddr(str(msg.get("From", "")))[1].lower()
    subject = str(msg.get("Subject", ""))
    if sender in ctx.known_people and sender_is_internal(
        msg, authserv_id=ctx.authserv_id, domains=ctx.domains
    ):
        kind = "internal"
        decided.append("rule:internal")
    elif msg.get("List-Unsubscribe") or msg.get("List-Id"):
        kind = "newsletter"
        decided.append("rule:list")
    if kind in ("information", "newsletter") and urgency != "high":
        urgency = "low"
    categories: list[str] = []
    target_folder = None
    for rule in ctx.rules.all():
        if not rule.applies(sender, subject):
            continue
        decided.append(f"person:{rule.match}")
        if rule.field == "kind":
            kind = rule.set_to
        elif rule.field == "urgency":
            urgency = rule.set_to
        elif rule.field == "category":
            categories.append(rule.set_to)
        else:
            target_folder = rule.set_to
    i_wait = thread is not None and thread in ctx.awaiting_threads
    return Classification(
        kind, urgency, waits, i_wait, reason, tuple(categories), target_folder, tuple(decided)
    )


@dataclass
class Corrections:
    person: str
    _seen: dict[tuple[str, str, str], list[str]] = field(default_factory=dict)

    def record(self, *, sender: str, field: str, value: str, sentence: str) -> Rule | None:
        key = (sender.lower(), field, value)
        self._seen.setdefault(key, []).append(sentence[:200])
        if len(self._seen[key]) == PROPOSAL_AFTER:
            return Rule("from", sender.lower(), field, value)
        return None
