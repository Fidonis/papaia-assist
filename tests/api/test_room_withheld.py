"""The note on withheld content and catching up, on the pages and the module API (ADR 0057).

Only the asker sees the note "Only visible to you" under an answer from which
content was left out (F-ASS-20, ASS-24); page and API give it to nobody else,
and the channel keeps none of the core's words for it. "What did I miss?"
shows the person a summary whose every statement links to a message of the
room; nothing of it is stored (F-ASS-22, ASS-25).
"""

from __future__ import annotations

import re
from typing import Any

import pytest

from app.core.group_rooms import CATCH_UP_LIMIT, CatchUpError
from app.core.turn import WITHHELD_PART

from .test_rooms import add, answer, api, client, create, page, say

CANARY = "KANARIE-7f3c"
QUESTION = "Was steht im Vertrag Nord?"


# A fixed moment in the middle of a second (2026-01-01 00:00:00.5 UTC): rooms
# built on it carry the same timestamps however long building them takes.
FROZEN = 1_767_225_600.5


def _room_with_answer(
    *, withheld: bool, note_text: str = "x", at: float | None = None
) -> tuple[Any, ...]:
    c, s, core, _, rows = client(at=at)
    rid = create(c)
    assert add(c, rid, "Ben Berg") == add(c, rid, "cem@example.org") == 303
    assert say(c, rid, "anna", QUESTION, ask=True) == 303
    [event] = core.events
    assert answer(c, event, "Im Vertrag steht D-alle.") == 200
    if withheld:
        assert answer(c, event, note_text, WITHHELD_PART) == 200
    return c, s, core, rid, rows


def _idem(c: Any, rid: str) -> str:
    """The key the page draws into the note's form for one press of its button."""
    html = c.get(f"/rooms/{rid}", headers=page("anna")).text
    [key] = re.findall(r'name="idem" value="([0-9a-f]{32})"', html)
    return str(key)


def _lines(c: Any, rid: str, who: str) -> list[dict[str, Any]]:
    r = c.get(f"/api/v1/me/rooms/{rid}/lines", headers=api(who))
    assert r.status_code == 200
    return list(r.json()["lines"])


@pytest.mark.req("SE-10", "SE-12")
def test_only_the_asker_sees_the_note_on_the_page_and_the_api() -> None:
    # ASS-24-A1: anna asks in a room with ben and cem.
    c, _, _, rid, rows = _room_with_answer(withheld=True)
    anna = c.get(f"/rooms/{rid}", headers=page("anna")).text
    assert "Only visible to you" in anna and "It was left out here." in anna
    assert f"/rooms/{rid}/messages/" in anna and "Show the full answer only to me" in anna
    assert 'aria-label="Only visible to you"' in anna and "#pk-icon-lock" in anna
    assert [x["sender"] for x in _lines(c, rid, "anna")] == ["person", "assistant", "notice"]
    for who in ("ben", "cem"):
        html = c.get(f"/rooms/{rid}", headers=page(who)).text
        assert "Only visible to you" not in html and "left out" not in html
        assert "private-answer" not in html
        assert [x["sender"] for x in _lines(c, rid, who)] == ["person", "assistant"]
    # ASS-24-A6: one row in the security log, for the asker, without content.
    [row] = [r for r in rows if r.get("operation") == "room_withheld_notice"]
    assert row["sub"] == "anna" and row["object_ref"] == {"type": "room", "id": rid}
    assert "Vertrag" not in str(row) and "ben" not in str(row) and "cem" not in str(row)


def _seen_by_cem(*, withheld: bool, at: float) -> tuple[list[dict[str, Any]], str]:
    """Cem's lines over the API and the page fragment, the room id neutralised."""
    c, _, _, rid, _ = _room_with_answer(withheld=withheld, at=at)
    fragment = c.get(f"/rooms/{rid}/lines", headers=page("cem")).text.replace(rid, "R")
    return _lines(c, rid, "cem"), fragment


@pytest.mark.req("SE-12")
def test_the_room_looks_the_same_for_another_member_with_and_without_withheld_hits() -> None:
    # ASS-24-A2: compared from cem's side, including metadata and length. Both
    # rooms run on the same frozen clock, so the timestamps stay in the comparison.
    with_hits = _seen_by_cem(withheld=True, at=FROZEN)
    without = _seen_by_cem(withheld=False, at=FROZEN)
    assert with_hits == without
    assert len(with_hits[1]) == len(without[1])
    assert [line["at"] for line in with_hits[0]] == [int(FROZEN)] * 2


@pytest.mark.req("SE-12")
def test_the_comparison_of_both_rooms_still_sees_their_timestamps() -> None:
    # ASS-24-A2: the frozen clock hides no field; one second apart, cem's lines differ.
    earlier = _seen_by_cem(withheld=False, at=FROZEN)
    later = _seen_by_cem(withheld=False, at=FROZEN + 1)
    assert earlier[0] != later[0]
    assert [line["at"] for line in later[0]] == [int(FROZEN) + 1] * 2


@pytest.mark.req("SE-12")
def test_the_channel_keeps_none_of_the_cores_words_for_the_note() -> None:
    # Leak test: whatever the core sends with the note, only the fixed sentence shows.
    c, _, _, rid, _ = _room_with_answer(withheld=True, note_text=f"Dokument {CANARY} von Ben")
    for who in ("anna", "ben", "cem"):
        assert CANARY not in c.get(f"/rooms/{rid}", headers=page(who)).text
        assert CANARY not in str(_lines(c, rid, who))


@pytest.mark.req("SE-10", "AR-10")
def test_the_full_answer_goes_to_the_askers_own_conversation_and_back() -> None:
    c, s, core, rid, rows = _room_with_answer(withheld=True)
    lines = _lines(c, rid, "anna")
    question, seq = lines[0]["seq"], lines[1]["seq"]
    url = f"/rooms/{rid}/messages/{seq}/private-answer"
    idem = _idem(c, rid)
    for who in ("ben", "cem", "dora"):
        r = c.post(url, headers=page(who), data={"csrf": "c1", "idem": idem})
        assert r.status_code == 404
    assert c.post(url, headers=page("anna"), data={"csrf": "x", "idem": idem}).status_code == 403
    r = c.post(url, headers=page("anna"), data={"csrf": "c1", "idem": idem})
    assert r.status_code == 303
    assert r.headers["location"] == f"/chat?from=assistant:room:{rid}&m={question}"
    direct = core.events[-1]["data"]
    assert direct["direct"] is True and direct["room"] != core.events[0]["data"]["room"]
    assert direct["text"] == f"Question from the room Projekt Nord: {QUESTION}"
    chat = c.get(r.headers["location"], headers=page("anna")).text
    assert f"Question from the room Projekt Nord: {QUESTION}" in chat
    assert f'href="/rooms/{rid}#m-{question}"' in chat and "Back to Projekt Nord" in chat
    # Nothing new in the room (ASS-24-A6), one row in the security log.
    assert len(_lines(c, rid, "ben")) == 2  # noqa: PLR2004 - question and answer
    assert [r["sub"] for r in rows if r.get("operation") == "room_private_answer"] == ["anna"]
    # A room the person is no member of gives no way back.
    other = c.get(f"/chat?from=assistant:room:{'0' * 32}&m=1", headers=page("anna")).text
    assert "Back to" not in other


@pytest.mark.req("NF-09")
def test_pressing_the_button_twice_asks_the_core_once() -> None:
    # F-ASS-20 `pk_idem`: a double submit or a reload of the POST is dropped.
    c, _, core, rid, rows = _room_with_answer(withheld=True)
    seq = _lines(c, rid, "anna")[1]["seq"]
    url = f"/rooms/{rid}/messages/{seq}/private-answer"
    idem = _idem(c, rid)
    before = len(core.events)
    for _ in range(2):
        r = c.post(url, headers=page("anna"), data={"csrf": "c1", "idem": idem})
        assert r.status_code == 303
    assert len(core.events) == before + 1
    chat = c.get(r.headers["location"], headers=page("anna")).text
    assert chat.count(f"Question from the room Projekt Nord: {QUESTION}") == 1
    assert [r["sub"] for r in rows if r.get("operation") == "room_private_answer"] == ["anna"]
    # A new press of the button is a new question.
    r = c.post(url, headers=page("anna"), data={"csrf": "c1", "idem": _idem(c, rid)})
    assert r.status_code == 303 and len(core.events) == before + 2


@pytest.mark.req("AR-10")
def test_the_full_answer_needs_a_valid_key_of_the_form() -> None:
    c, _, core, rid, _ = _room_with_answer(withheld=True)
    seq = _lines(c, rid, "anna")[1]["seq"]
    url = f"/rooms/{rid}/messages/{seq}/private-answer"
    before = len(core.events)
    for data in ({"csrf": "c1"}, {"csrf": "c1", "idem": "../x"}, {"csrf": "c1", "idem": "A" * 32}):
        assert c.post(url, headers=page("anna"), data=data).status_code == 422
    assert len(core.events) == before


class Summary:
    def __init__(self, answer: object = None, *, error: bool = False) -> None:
        self.answer, self.error = answer, error
        self.asked: list[tuple[list[dict[str, str]], str]] = []

    async def __call__(self, lines: list[dict[str, str]], lang: str) -> object:
        self.asked.append((lines, lang))
        if self.error:
            raise CatchUpError("ASSIST-ROOM-CATCHUP-DOWN")
        return self.answer


def _forty() -> tuple[Any, ...]:
    c, s, core, _, rows = client()
    rid = create(c)
    assert add(c, rid, "Ben Berg") == add(c, rid, "cem@example.org") == 303
    for i in range(1, 41):
        assert say(c, rid, "anna" if i % 2 else "cem", f"Nachricht {i}") == 303
    return c, s, rid, rows


@pytest.mark.req("FA-05", "SE-10")
def test_catching_up_shows_statements_with_links_only_to_the_person() -> None:
    # ASS-25-A1: five statements, each with the id of a message of the room.
    c, s, rid, rows = _forty()
    seqs = [x["seq"] for x in _lines(c, rid, "ben")]
    s.catch_up = Summary(
        {"aussagen": [{"text": f"Aussage {i}", "belege": [str(seqs[i * 3])]} for i in range(5)]}
    )
    r = c.post(f"/rooms/{rid}/catch-up", headers=page("ben"), data={"csrf": "c1"})
    assert r.status_code == 200
    links = re.findall(rf'href="/rooms/{rid}#m-(\d+)"', r.text)
    assert links == [str(seqs[i * 3]) for i in range(5)]
    assert all(f"Aussage {i}" in r.text for i in range(5)) and "Only visible to you" in r.text
    assert all(f'id="m-{seqs[i * 3]}"' in r.text for i in range(5))
    # Not stored: neither the next page of ben nor anyone else shows it.
    for who in ("ben", "anna", "cem"):
        assert "Aussage 0" not in c.get(f"/rooms/{rid}", headers=page(who)).text
        assert "Aussage 0" not in str(_lines(c, rid, who))
    [row] = [x for x in rows if x.get("operation") == "room_catch_up"]
    assert row["sub"] == "ben" and "Aussage" not in str(row)


@pytest.mark.req("FA-05", "SE-12")
def test_statements_without_valid_evidence_do_not_appear() -> None:
    # ASS-25-A2: six statements, one without evidence and one from another room.
    c, s, rid, _ = _forty()
    seqs = [x["seq"] for x in _lines(c, rid, "ben")]
    good = [{"text": f"Gut {i}", "belege": [str(seqs[i])]} for i in range(4)]
    s.catch_up = Summary(
        {
            "aussagen": [
                *good[:2],
                {"text": f"Ohne {CANARY}", "belege": []},
                {"text": f"Fremd {CANARY}", "belege": ["987654"]},
                *good[2:],
            ]
        }
    )
    r = c.post(f"/rooms/{rid}/catch-up", headers=page("ben"), data={"csrf": "c1"})
    assert [m for m in re.findall(r"Gut \d", r.text)] == ["Gut 0", "Gut 1", "Gut 2", "Gut 3"]
    assert CANARY not in r.text


@pytest.mark.req("FA-05", "FA-11")
def test_without_the_model_the_person_gets_the_fixed_text_and_keeps_her_read_mark() -> None:
    c, s, rid, _ = _forty()
    s.catch_up = Summary(error=True)
    r = c.post(f"/rooms/{rid}/catch-up", headers=page("ben"), data={"csrf": "c1"})
    assert r.status_code == 200 and "the model cannot be reached" in r.text
    s.catch_up = Summary({"aussagen": []})
    c.post(f"/rooms/{rid}/catch-up", headers=page("ben"), data={"csrf": "c1"})
    assert len(s.catch_up.asked[0][0]) == 40  # noqa: PLR2004 - all lines since the join


@pytest.mark.req("SE-10", "AR-10")
def test_catching_up_needs_membership_and_the_form_token() -> None:
    c, s, rid, _ = _forty()
    s.catch_up = Summary({"aussagen": []})
    assert (
        c.post(f"/rooms/{rid}/catch-up", headers=page("dora"), data={"csrf": "c1"}).status_code
        == 404
    )
    assert (
        c.post(f"/rooms/{rid}/catch-up", headers=page("ben"), data={"csrf": "x"}).status_code == 403
    )
    r = c.post(f"/rooms/{rid}/catch-up", headers=page("ben"), data={"csrf": "c1", "extra": "1"})
    assert r.status_code == 422 and s.catch_up.asked == []


@pytest.mark.req("NF-09", "FA-11")
def test_catching_up_is_limited_per_person_and_room() -> None:
    # A failing model does not move the read mark; one member cannot ask it on and on.
    c, s, rid, _ = _forty()
    s.catch_up = Summary(error=True)
    url = f"/rooms/{rid}/catch-up"
    for _ in range(CATCH_UP_LIMIT):
        assert c.post(url, headers=page("ben"), data={"csrf": "c1"}).status_code == 200
    r = c.post(url, headers=page("ben"), data={"csrf": "c1"})
    assert r.status_code == 429 and r.json()["code"] == "ASSIST-ROOM-CATCHUP-BUSY"
    assert len(s.catch_up.asked) == CATCH_UP_LIMIT
    # Another member of the same room still may.
    assert c.post(url, headers=page("cem"), data={"csrf": "c1"}).status_code == 200
