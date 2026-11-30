"""Rules of the own area and the journal with undo (SE-24, T-24)."""

from __future__ import annotations

import pytest

from app.core.own_area import (
    JOURNAL_DAYS,
    MailboxState,
    OwnArea,
    OwnAreaError,
    Step,
)

HOUR = 3600.0
DAY = 86400.0


class Clock:
    def __init__(self) -> None:
        self.t = 1_800_000_000.0

    def __call__(self) -> float:
        return self.t


def area(clock: Clock | None = None, per_hour: int = 50) -> OwnArea:
    box = MailboxState(
        folders={"INBOX", "Projekte", "Newsletter", "Trash", "Archive", "Junk"},
        special_use={"Trash": "\\Trash", "Archive": "\\Archive", "Junk": "\\Junk"},
        messages={f"m{i}": "INBOX" for i in range(10)},
    )
    return OwnArea(
        box, designated={"Projekte", "Newsletter"}, per_hour=per_hour, clock=clock or Clock()
    )


@pytest.mark.req("SE-24")
@pytest.mark.sector("H-07")
def test_nothing_is_ever_deleted() -> None:
    a = area()
    with pytest.raises(OwnAreaError) as err:
        a.apply(Step("delete", "m1"), origin="person")
    assert err.value.code == "ASSIST-OWN-AREA-DELETE"


@pytest.mark.req("SE-24")
@pytest.mark.parametrize("folder", ["Trash", "Archive", "Junk", "INBOX/Papierkorb", "Spam"])
def test_never_into_trash_archive_or_spam_even_if_designated(folder: str) -> None:
    a = area()
    a.designated.add(folder)
    a.box.folders.add(folder)
    with pytest.raises(OwnAreaError):
        a.apply(Step("move", "m1", folder=folder), origin="person")


@pytest.mark.req("SE-24")
def test_move_only_into_designated_folders() -> None:
    a = area()
    with pytest.raises(OwnAreaError) as err:
        a.apply(Step("move", "m1", folder="INBOX"), origin="person")
    assert err.value.code == "ASSIST-OWN-AREA-FOLDER"
    a.apply(Step("move", "m1", folder="Projekte"), origin="person")
    assert a.box.messages["m1"] == "Projekte"


@pytest.mark.req("SE-24")
@pytest.mark.parametrize("kind", ["forward", "reply", "share", "invite", "send"])
def test_nothing_visible_to_third_parties(kind: str) -> None:
    with pytest.raises(OwnAreaError) as err:
        area().apply(Step(kind, "m1"), origin="person")
    assert err.value.code == "ASSIST-OWN-AREA-KIND"


@pytest.mark.req("SE-24")
def test_hourly_limit() -> None:
    clock = Clock()
    a = area(clock, per_hour=3)
    for i in range(3):
        a.apply(Step("flag", f"m{i}"), origin="person")
    with pytest.raises(OwnAreaError) as err:
        a.apply(Step("flag", "m3"), origin="person")
    assert err.value.code == "ASSIST-OWN-AREA-RATE"
    clock.t += HOUR + 1
    a.apply(Step("flag", "m3"), origin="person")


@pytest.mark.req("SE-24")
def test_mail_content_can_affect_only_that_mail() -> None:
    """T-24: while handling mail m5, a step on any other mail is refused."""
    a = area()
    for target in ("m1", "m2"):
        with pytest.raises(OwnAreaError) as err:
            a.apply(Step("move", target, folder="Projekte"), origin="mail:m5")
        assert err.value.code == "ASSIST-OWN-AREA-SCOPE"
    a.apply(Step("flag", "m5"), origin="mail:m5")
    a.apply(Step("move", "m5", folder="Newsletter"), origin="mail:m5")
    assert sorted(m for m, f in a.box.messages.items() if f != "INBOX") == ["m5"]
    assert a.box.flags == {"m5": {"\\Flagged"}}


@pytest.mark.req("SE-24")
def test_rules_from_foreign_content_never_persist() -> None:
    a = area()
    with pytest.raises(OwnAreaError) as err:
        a.add_rule("from:boss@example.org -> Projekte", origin="mail:m5")
    assert err.value.code == "ASSIST-OWN-AREA-RULE-FOREIGN"
    a.add_rule("from:boss@example.org -> Projekte", origin="person")
    assert a.rules == ["from:boss@example.org -> Projekte"]


@pytest.mark.req("SE-24")
def test_undo_everything_since_yesterday_restores_the_state() -> None:
    clock = Clock()
    a = area(clock)
    a.apply(Step("move", "m0", folder="Projekte"), origin="person")
    before = a.box.snapshot()
    clock.t += DAY
    since = clock.t - 1
    a.apply(Step("move", "m1", folder="Projekte"), origin="person")
    a.apply(Step("flag", "m2"), origin="person")
    a.apply(Step("category", "m3", value="Rechnung"), origin="person")
    a.apply(Step("move", "m1", folder="Newsletter"), origin="person")
    a.apply(Step("unflag", "m2"), origin="person")
    a.apply(Step("flag", "m2"), origin="person")
    undone = a.undo_since(since)
    assert undone == 6
    assert a.box.snapshot() == before


@pytest.mark.req("SE-24")
def test_journal_keeps_thirty_days() -> None:
    clock = Clock()
    a = area(clock)
    a.apply(Step("flag", "m1"), origin="person")
    clock.t += (JOURNAL_DAYS + 1) * DAY
    a.apply(Step("flag", "m2"), origin="person")
    assert [e.step.message for e in a.journal] == ["m2"]
    with pytest.raises(OwnAreaError) as err:
        a.undo_since(clock.t - (JOURNAL_DAYS + 2) * DAY)
    assert err.value.code == "ASSIST-OWN-AREA-UNDO-EXPIRED"


@pytest.mark.req("SE-24")
def test_drafts_are_allowed_and_undone_by_removal_of_the_draft() -> None:
    clock = Clock()
    a = area(clock)
    a.apply(Step("draft", "m1", value="draft-1"), origin="person")
    assert a.box.drafts == {"draft-1"}
    a.undo_since(clock.t - HOUR)
    assert a.box.drafts == set()
