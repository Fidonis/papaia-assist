"""After a restore: held occasions, new delegation keys, a fallback at most once (ASS-19-A3, A4).

A restore brings back the sealed delegations, but `assist-key-init` makes a new
sealing key, because the key's volume is not backed up. The gate then opens
none of them: a reminder on an occasion stands on "angehalten" and never asks
the archive with another account. Reminders by time and the memory need no
delegation and go on. A new grant of the person releases her held reminders.
"""

from __future__ import annotations

import asyncio
import copy
import uuid
from collections.abc import Coroutine
from datetime import UTC, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from papaia_kit.erasure import ErasureKey, JournalEntry, Kind
from unit.test_delivery import EVENING, Stage
from unit.test_gate_occasions import ARCHIVE, Archive, Exchange, _doc

from app.auth.delegations import GateDelegations, MemoryDelegationStore
from app.auth.renewal import Renewed
from app.auth.sealed import SealedStore
from app.channels.web import MemoryWebChat
from app.core import occasions as occ
from app.core.occasions import Condition, Event, Occasion, OccasionCard
from app.core.reminders import Job, MemoryReminders, Outcome
from app.core.shared import MemoryShared
from app.ops.erasure import MemorySeq, Restored, apply_entry, post_restore
from app.services.gate_occasions import OccasionLink

START = datetime(2026, 11, 20, 8, 0, tzinfo=UTC)
KEY = ErasureKey(b"k" * 32)


def _run[T](coro: Coroutine[Any, Any, T]) -> T:
    return asyncio.run(coro)


class Provider:
    """The identity provider as the gate redeems a code of a fresh sign-in."""

    def __init__(self, now: float) -> None:
        self.now = now
        self.ended: list[str] = []

    async def redeem_claims(
        self, code: str, verifier: str, redirect_uri: str
    ) -> tuple[dict[str, Any], str]:
        del verifier, redirect_uri
        return {"sub": "anna", "auth_time": self.now}, f"offline-{code}"

    async def renew(self, offline: str) -> Renewed:
        return Renewed(offline, None)  # named by its grant; the token stays as it is

    async def end(self, offline: str) -> bool:
        self.ended.append(offline)
        return True


class LinkSource:
    """`app.core.occasions.Source` straight onto the gate's link."""

    def __init__(self, link: OccasionLink) -> None:
        self.link = link

    async def search(self, person: str, occasion: Occasion) -> list[Event]:
        return await self.link.search(person, occasion)

    async def visible(self, person: str, event: Event) -> bool:
        return await self.link.visible(person, event.catalog_id, event.resource_id)


async def _free(owner: str) -> bool:
    del owner
    return False


def _gate(store: MemoryDelegationStore, sealed: SealedStore) -> GateDelegations:
    return GateDelegations(store, sealed, Provider(START.timestamp()), clock=START.timestamp)


def _grant(gate: GateDelegations, code: str) -> None:
    _run(
        gate.grant(
            "anna",
            code,
            "v",
            "https://assistant.example.org/delegation/callback",
            purposes=frozenset({"assist.event"}),
            max_days=30,
        )
    )


def _check(
    store: MemoryReminders, link: OccasionLink, chat: MemoryWebChat, now: datetime
) -> list[Outcome]:
    outcomes: list[Outcome] = []

    async def send(job: Job) -> bool:
        if job.kind != occ.KIND:
            return False
        outcomes.append(await occ.check(store, LinkSource(link), chat, job, now=now, stopped=_free))
        return True

    _run(store.fire_due(now, send))
    return outcomes


def _rule(store: MemoryReminders) -> str:
    card = OccasionCard("Rechnung von Lieferant Y", ARCHIVE, Condition(17), "einmalig", "x")
    saved = _run(occ.create(store, "anna", card, now=START, zone=ZoneInfo("Europe/Berlin")))
    return saved.id


@pytest.mark.req("FA-61", "OP-05")
def test_with_new_delegation_keys_occasions_are_held_until_she_grants_again() -> None:
    # ASS-19-A4: restore on a stack with new key material of the delegations.
    delegations = MemoryDelegationStore()
    _grant(_gate(delegations, SealedStore.with_new_master_key()), "c1")
    store, chat = MemoryReminders(), MemoryWebChat()
    rid = _rule(store)
    by_time = _run(store.create("anna", "Zeit", START + timedelta(hours=2), "UTC", max_active=9))
    backup = copy.deepcopy((delegations, store, chat))

    # Restore: rows back, the sealing key is new; `post-restore` before the start.
    delegations, store, chat = backup
    gate = _gate(delegations, SealedStore.with_new_master_key())
    assert _run(post_restore(store, now=START + timedelta(hours=1))) == {
        "reminders_held": 1,
        "reminders_caught_up": 0,
    }
    archive, exchange = Archive(), Exchange()
    link = OccasionLink(archive, gate, exchange)
    archive.docs.append(_doc(42, {"anna"}, 70))

    # She signs in: the rule stands on "angehalten"; nothing asks the archive.
    assert _run(store.get("anna", rid)).state == "angehalten"  # type: ignore[union-attr]
    assert _run(gate.subject("anna", occ.PURPOSE)) is None
    assert _check(store, link, chat, START + timedelta(hours=1, minutes=30)) == []
    assert archive.calls == [] and exchange.steps == []
    # Reminders by time work: delivered at their time.
    assert _run(store.get("anna", by_time.id)).state == "geplant"  # type: ignore[union-attr]

    # She grants again (new key seals her new token); her held rules are released.
    _grant(gate, "c2")
    at = START + timedelta(hours=1, minutes=40)
    assert _run(store.release_occasions("anna", now=at, check_at=at + timedelta(minutes=5))) == 1
    released = _run(store.get("anna", rid))
    assert released is not None and released.state == "geplant"
    assert _check(store, link, chat, at + timedelta(minutes=5)) == ["delivered"]
    # Search and the check at delivery, each with her new delegation only.
    assert set(exchange.steps) == {("offline-c2", "anna", "mcp-paperless", "aud-mcp-paperless")}
    assert {p for p, _, _ in archive.calls} == {"anna"}
    # A second release finds nothing held.
    assert _run(store.release_occasions("anna", now=at, check_at=at)) == 0


@pytest.mark.req("FA-61")
def test_a_rule_whose_sealed_delegation_does_not_open_is_held_not_served_otherwise() -> None:
    delegations = MemoryDelegationStore()
    _grant(_gate(delegations, SealedStore.with_new_master_key()), "c1")
    gate = _gate(delegations, SealedStore.with_new_master_key())
    store, chat = MemoryReminders(), MemoryWebChat()
    rid = _rule(store)
    archive, exchange = Archive(), Exchange()
    archive.docs.append(_doc(42, {"anna"}, 2))
    link = OccasionLink(archive, gate, exchange)
    assert _check(store, link, chat, START + timedelta(minutes=5)) == ["settled"]
    # Held, one notice, no token of any other account, the archive never asked.
    assert _run(store.get("anna", rid)).state == "angehalten"  # type: ignore[union-attr]
    assert exchange.steps == [] and archive.calls == []
    notices = [ln.text for ln in _run(chat.lines("anna"))]
    assert len(notices) == 1 and "angehalten" in notices[0]


def test_release_touches_only_her_own_held_rules() -> None:
    store = MemoryReminders()
    rid = _rule(store)
    other = _run(
        store.create_occasion(
            "ben",
            "Ben",
            Occasion(ARCHIVE, Condition(17), "einmalig", START).as_dict(),
            "UTC",
            check_at=START + timedelta(minutes=5),
        )
    )
    _run(post_restore(store, now=START + timedelta(minutes=1)))
    assert _run(store.release_occasions("anna", now=START, check_at=START)) == 1
    assert _run(store.get("anna", rid)).state == "geplant"  # type: ignore[union-attr]
    assert _run(store.get("ben", other.id)).state == "angehalten"  # type: ignore[union-attr]


# --- a fallback after a restore ----------------------------------------------------


def _delivery_entry(key: str, seq: int = 1) -> JournalEntry:
    return JournalEntry(
        id=str(uuid.uuid4()),
        module="assist",
        seq=seq,
        kind=Kind.DELIVERY,
        object_ref=key,
        subject_ref=KEY.subject_ref("anna"),
        at="2026-11-20T21:11:00.000Z",
        reason="delivered",
    )


@pytest.mark.req("FA-63", "OP-05")
def test_a_fallback_sent_after_the_backup_is_not_sent_again_with_its_journal_line() -> None:
    stage = Stage()
    rid = stage.remind(EVENING)
    assert stage.tick(EVENING) == ["delivered"]
    backup = copy.deepcopy((stage.store, stage.chat))
    assert stage.tick(EVENING + timedelta(minutes=11)) == ["delivered"]
    assert len(stage.outbox.sent) == 1

    stage.store, stage.chat = backup
    stage.outbox.sent.clear()
    key = f"reminder:{rid}:2026-11-20T21:00:00Z:2"
    restored = Restored.of_process(MemoryShared(), stage.store, MemorySeq())
    _run(apply_entry(_delivery_entry(key), restored, KEY, EVENING + timedelta(minutes=30)))
    _run(post_restore(stage.store, now=EVENING + timedelta(minutes=30)))
    assert stage.tick(EVENING + timedelta(minutes=30)) == ["settled"]
    assert stage.outbox.sent == []


@pytest.mark.req("FA-63", "OP-05")
def test_a_caught_up_delivery_plans_no_fallback() -> None:
    stage = Stage()
    stage.remind(EVENING)
    backup = copy.deepcopy((stage.store, stage.chat))
    stage.tick(EVENING)

    # The line of the first delivery is lost with the journal.
    stage.store, stage.chat = backup
    at = EVENING + timedelta(minutes=20)
    assert _run(post_restore(stage.store, now=at)) == {
        "reminders_held": 0,
        "reminders_caught_up": 1,
    }
    assert stage.tick(at) == ["delivered"]
    (line,) = stage.lines()
    assert "Nachgeholt nach einer Wiederherstellung" in line
    assert stage.tick(at + timedelta(minutes=11)) == []
    assert stage.tick(at + timedelta(hours=3)) == []
    assert stage.outbox.sent == []


def test_post_restore_marks_a_job_deferred_by_quiet_hours_by_the_time_it_serves() -> None:
    store = MemoryReminders()
    r = _run(store.create("anna", "R", START, "UTC", max_active=9))
    due = _run(store.due(next(iter(store._jobs)), START))  # noqa: SLF001 - the one due job
    assert not isinstance(due, str)
    _run(store.defer(due, "due", START + timedelta(hours=10)))
    counts = _run(post_restore(store, now=START + timedelta(hours=1)))
    # The original job and the deferred one both serve 08:00, before the restore:
    # one reminder caught up.
    assert counts["reminders_caught_up"] == 1
    later = _run(store.due(list(store._jobs)[-1], START + timedelta(hours=10)))  # noqa: SLF001
    assert not isinstance(later, str)
    assert later.caught_up is True
    del r
