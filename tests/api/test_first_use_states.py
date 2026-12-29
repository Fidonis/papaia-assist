"""The delegation card and the empty states of the assistant (ASS-46-A2, ASS-46-A4).

ASS-46-A2: the card that asks for the delegation explains in at most three
sentences what it allows and that it can be revoked in My area; the rights
check in shared rooms is asked for separately, in a box of its own that is
not ticked. ASS-46-A4: "Zeig meine Erinnerungen" without any reminder answers
with one sentence that there is none and an example of how to create one,
never with an empty list.
"""

from __future__ import annotations

import asyncio
import html
import re
from typing import Any

import pytest
from papaia_kit.conformance.me_v2 import load_me_declaration

from app.api.state import Installation
from app.channels.web import MemoryWebChat
from app.core.reminder_intents import LIST, ReminderAction
from app.core.reminders import LIST_EMPTY, MemoryReminders
from app.i18n.catalog import translate
from app.routers import ui_cards

from .test_delegation_page import DE, session, setup  # noqa: F401 - the page's fixture
from .test_me_v2 import MANIFEST

_SENTENCE = re.compile(r"[^.!?]+[.!?]")


def _card(page: str) -> str:
    """The card of the delegation, up to the end of its form."""
    start = page.index('id="as-delegation"')
    return page[start : page.index("</form>", start)]


def _paragraphs(card: str) -> list[str]:
    return [
        html.unescape(re.sub(r"<[^>]+>", "", p)).strip()
        for p in re.findall(r"<p>(.*?)</p>", card, re.S)
    ]


@pytest.mark.req("SE-03", "AR-18")
@pytest.mark.parametrize("lang", ["de", "en"])
def test_the_delegation_card_explains_itself_in_at_most_three_sentences(
    setup: Any,  # noqa: F811
    lang: str,
) -> None:
    c, *_ = setup
    page = c.get(
        "/delegation?return_to=me:reminders:-", headers=session(**{"Accept-Language": lang})
    )
    assert page.status_code == 200
    said = " ".join(_paragraphs(_card(page.text)))
    sentences = _SENTENCE.findall(said)
    assert 1 <= len(sentences) <= 3, sentences
    # What it allows, and where it is taken back.
    if lang == "de":
        assert "Vollmacht" in said and "Mein Bereich" in said and "entziehen" in said
    else:
        assert "delegation" in said and "My area" in said and "revoke" in said


@pytest.mark.req("SE-03", "AR-18")
def test_the_rights_check_in_shared_rooms_is_asked_for_in_a_box_of_its_own(
    setup: Any,  # noqa: F811
) -> None:
    c, *_ = setup
    card = _card(c.get("/delegation?return_to=me:reminders:-", headers=session(**DE)).text)
    fieldsets = re.findall(r"<fieldset.*?</fieldset>", card, re.S)
    own = [f for f in fieldsets if 'value="room-check"' in f]
    assert len(own) == 1
    [room] = own
    # Its own question: no other purpose in it, and never ticked in advance.
    assert room.count('type="checkbox"') == 1
    assert 'value="room-check" checked' not in room
    assert "gemeinsamen Räumen" in room
    others = [f for f in fieldsets if f is not room]
    # Only the reminders are ticked in advance (ADR 0039).
    assert any('value="event" checked' in f and 'value="tools">' in f for f in others)


@pytest.mark.req("FA-63", "AR-18")
@pytest.mark.parametrize(
    ("lang", "none", "example"),
    [
        ("de", "Sie haben keine Erinnerungen geplant.", "Erinnere mich"),
        ("en", "You have no reminders planned.", "Remind me"),
    ],
)
def test_show_my_reminders_without_any_says_so_and_shows_how_to_create_one(
    lang: str, none: str, example: str
) -> None:
    state = Installation(chat=MemoryWebChat(), reminders=MemoryReminders())
    asyncio.run(ui_cards.from_core(state, "anna", "k1", ReminderAction(LIST, lang)))
    [line] = asyncio.run(state.chat.lines("anna"))
    first, _, rest = line.text.partition(" ")
    assert line.text.startswith(none)
    # One sentence that there is none, then one example to write.
    assert example in line.text.removeprefix(none)
    assert first and rest


@pytest.mark.req("FA-63", "FA-77")
@pytest.mark.parametrize("role", ["memory", "reminders"])
def test_my_area_says_in_one_sentence_that_nothing_is_there_and_shows_an_example(role: str) -> None:
    declaration = load_me_declaration(MANIFEST)
    group = next(g for g in declaration["groups"] if g.get("role") == role)
    for lang, example in (("de", "zum Beispiel"), ("en", "for example")):
        hint = " ".join(group["empty_hint"][lang].split())
        first = _SENTENCE.match(hint)
        assert first is not None and example not in first.group(0), hint
        assert example in hint, hint


@pytest.mark.req("FA-63", "FA-77")
def test_the_conversation_and_my_area_give_the_same_example_for_a_reminder() -> None:
    declaration = load_me_declaration(MANIFEST)
    group = next(g for g in declaration["groups"] if g.get("role") == "reminders")
    for lang in ("de", "en"):
        said = translate(LIST_EMPTY, lang)
        quoted = re.search(r"[‚'](.+?)[‘']", said)
        assert quoted is not None, said
        assert quoted.group(1) in " ".join(group["empty_hint"][lang].split())
