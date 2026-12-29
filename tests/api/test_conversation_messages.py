"""The six remaining messages of the conversation (ASS-46-A3; F-ASS-06 cases 3 to 8).

ASS-46-A3: each case is brought about, one message is sent, and the window
shows the case's own message of pattern 8 in the person's language, with its
cause and exactly one next step; the typed message stays in the history; no
status code, no raw English text in the German view, no endless waiting mark.

Cases 3, 4, 5 and 8 arise in assist-core's turn (the real turn with the real
gate rules; the model and the tool servers are stand-ins). Its sends reach
the window through `/channel/send` exactly as `HttpChannelSender` signs them.
Cases 6 and 7 arise in assist-api itself (the reminder card and the limit of
open reminders). Variable parts come from server-side values only and are
escaped in the window.
"""

from __future__ import annotations

import asyncio
import re
import time
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from guarantee.test_platform_tools_turn import SEARCH, Servers, ask, run, with_tools
from guarantee.test_tool_criteria_turn import UNGRANTED
from guarantee.test_turn import DM, event
from papaia_kit.errors import find_forbidden_patterns
from unit.test_memory_capture import Setup, remember

from app import states
from app.api.state import Installation
from app.auth.registry_grant import GrantMissingError
from app.channels.codec import encode_send, signed
from app.core.delivery import CHAT, MAIL, NONE, Delivery, Prefs
from app.core.platform_tools import ToolError
from app.core.turn import Outgoing

from .asgi import Client
from .platform import platform
from .test_shell_states import SECRET, TOKEN, as_, client, fragment

TITLED = replace(SEARCH, server_titles={"de": "Firmenwiki", "en": "Company wiki"})
TYPED = "Wie viel Urlaub habe ich noch?"
WINDOW = "web:anna"


def deliver(c: Client, o: Outgoing, *, cid: str = "c0ffee-60") -> int:
    """One send of the turn to the window, signed as assist-core signs it."""
    body, headers = signed(
        encode_send(WINDOW, o.text, o.key, source="assist-core", code=o.code, params=o.params),
        SECRET,
        now=int(time.time()),
    )
    headers["X-Correlation-Id"] = cid
    return c.post("/channel/send", content=body, headers=headers).status_code


def ask_window(c: Client, text: str = TYPED) -> None:
    r = c.post("/chat", headers=fragment(), data={"csrf": TOKEN, "text": text})
    assert r.status_code == 200


def _block(html: str) -> str:
    [found] = re.findall(r'<div class="pk-error" role="alert".*?</div>', html, re.S)
    return str(found)


def _visible(fragment_html: str) -> str:
    # Part 3 carries the reference, which the kit exempts from the patterns.
    rest = re.sub(r'<p data-pk-part="id">.*?</p>', "", fragment_html, flags=re.S)
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", rest)).strip()


def check_window(  # noqa: PLR0913 - one case in both languages
    c: Client,
    code: str,
    *,
    de: str,
    en: str,
    typed: str = TYPED,
    href: str | None = None,
) -> None:
    """The case's own message in German and in English, as ASS-46-A3 expects it."""
    for lang, what, other in (("de", de, en), ("en", en, de)):
        html = c.get("/chat/lines", headers=as_(lang=lang)).text
        assert html.count('class="pk-error"') == 1, lang
        block = _block(html)
        assert f'data-as-code="{code}"' in block
        assert what in _visible(block), (lang, _visible(block))
        # Exactly one next step: one part 2, with at most one button or link.
        [todo] = re.findall(r'<p data-pk-part="todo">(.*?)</p>', block, re.S)
        links = re.findall(r"<a\b[^>]*>", todo)
        assert len(links) == (1 if href else 0), todo
        if href:
            assert f'href="{href}"' in links[0] and 'class="pk-btn"' in links[0]
        assert len(re.findall(r"[.!?](?:\s|<|$)", _visible(todo))) == 1, todo
        # The typed message stays in the history; nothing waits any more.
        assert f'data-as-from="person">{typed}</div>' in html
        assert "data-waiting" not in html and 'aria-busy="true"' not in html
        # No status code, module code or other technical text in what is shown.
        assert find_forbidden_patterns(_visible(block), "message") == [], _visible(block)
        assert other not in html, lang
        # No line of the model's own text stands for the case.
        assert "Interner Fehler" not in html and "Internal error" not in html


def coded(outgoing: list[Outgoing], code: str) -> Outgoing:
    [found] = [o for o in outgoing if o.code == code]
    return found


# --- case 3: integration stopped --------------------------------------------------


@pytest.mark.req("AR-15", "AR-18")
@pytest.mark.parametrize("cause", ["ASSIST-GATE-STOPPED", "ASSIST-TOOLS-UNREACHABLE"])
def test_ass_46_a3_case_3_a_stopped_integration_has_its_own_message(cause: str) -> None:
    """ASS-46-A3 case 3: the integration of the catalog is stopped; the window says which."""
    servers = Servers()
    servers.error = ToolError(cause)
    r, *_ = run(event(TYPED), with_tools(TITLED), ask(), servers, TITLED)
    o = coded(r.outgoing, "ASSIST-INTEGRATION-STOPPED")
    assert o.room == DM and o.params == {"integration": "Firmenwiki"}
    c, _, _ = client()
    ask_window(c)
    for sent in r.outgoing:
        assert deliver(c, sent) == 200
    check_window(
        c,
        "ASSIST-INTEGRATION-STOPPED",
        de="Assistant kann die Anbindung „Firmenwiki“ gerade nicht nutzen",
        en="Assistant cannot use the integration “Firmenwiki” right now",
    )


# --- case 4: integration not released ---------------------------------------------


@pytest.mark.req("AR-15", "AR-18")
def test_ass_46_a3_case_4_an_integration_not_released_has_its_own_message() -> None:
    """ASS-46-A3 case 4: the integration is not released for the person."""
    servers = Servers()
    servers.error = ToolError("ASSIST-TOOLS-NOT-RELEASED")
    r, *_ = run(event(TYPED), with_tools(TITLED), ask(), servers, TITLED)
    o = coded(r.outgoing, "ASSIST-INTEGRATION-NOT-RELEASED")
    assert o.params == {"integration": "Firmenwiki"}
    c, _, _ = client()
    ask_window(c)
    for sent in r.outgoing:
        assert deliver(c, sent) == 200
    check_window(
        c,
        "ASSIST-INTEGRATION-NOT-RELEASED",
        de="Die Anbindung „Firmenwiki“ ist für Sie nicht freigeschaltet.",
        en="The integration “Firmenwiki” is not released for you.",
    )


# --- case 5: delegation expired or revoked ----------------------------------------


@pytest.mark.req("AR-15", "AR-18", "SE-03")
@pytest.mark.parametrize("how", ["missing", "revoked"])
def test_ass_46_a3_case_5_an_expired_delegation_leads_to_renewing_it(how: str) -> None:
    """ASS-46-A3 case 5: without a valid delegation the next step is "Vollmacht erneuern"."""
    servers = Servers()
    tool = UNGRANTED if how == "missing" else TITLED
    if how == "revoked":
        # The gate refuses the exchange: the delegation ran out or was revoked.
        servers.error = GrantMissingError("no grant", "ASSIST-GRANT-MISSING")
    r, *_ = run(event(TYPED), with_tools(tool, disclosed=frozenset({DM})), ask(), servers, tool)
    o = coded(r.outgoing, "ASSIST-DELEGATION-EXPIRED")
    assert o.room == DM and o.params == {}
    c, _, _ = client(delegation=object())
    ask_window(c)
    for sent in r.outgoing:
        assert deliver(c, sent) == 200
    check_window(
        c,
        "ASSIST-DELEGATION-EXPIRED",
        de="Ihre Vollmacht für Assistant fehlt, ist abgelaufen oder wurde entzogen.",
        en="Your delegation for Assistant is missing, has expired or was revoked.",
        href="/delegation",
    )
    assert "Vollmacht erneuern" in c.get("/chat/lines", headers=as_()).text
    assert "Renew delegation" in c.get("/chat/lines", headers=as_(lang="en")).text


@pytest.mark.req("AR-15")
def test_without_a_delegation_page_the_next_step_is_the_sentence_alone() -> None:
    c, _, _ = client()
    ask_window(c)
    o = Outgoing(WINDOW, "x", "k-1", "ASSIST-DELEGATION-EXPIRED")
    assert deliver(c, o) == 200
    todo = re.findall(r'<p data-pk-part="todo">(.*?)</p>', c.get("/chat/lines", headers=as_()).text)
    assert todo == ["Erneuern Sie Ihre Vollmacht."]


# --- case 6: mail chosen but not set up -------------------------------------------


class Chosen:
    """The person's preference in My area: mail first."""

    def __init__(self, preferred: str = MAIL, fallback: str = CHAT) -> None:
        self.preferred, self.fallback = preferred, fallback

    async def prefs(self, person: str) -> Prefs:
        return Prefs(self.preferred, self.fallback)


def _reminder_form(text: str = "Anruf beim Amt") -> dict[str, str]:
    day = (datetime.now(UTC) + timedelta(days=2)).strftime("%Y-%m-%d")
    return {"csrf": TOKEN, "text": text, "date": day, "time": "09:00"}


@pytest.mark.req("AR-15", "AR-18")
def test_ass_46_a3_case_6_mail_chosen_but_not_set_up_has_its_own_message() -> None:
    """ASS-46-A3 case 6: mail is her channel, the installation has no mail exit."""
    c, s, _ = client(delivery=Delivery(prefs=Chosen()), platform=platform())
    ask_window(c, "Erinnere mich übermorgen um 9 an den Anruf beim Amt.")
    r = c.post("/chat/reminders", headers=as_(), data=_reminder_form())
    assert r.status_code == 303
    # The reminder is kept; it comes in the chat.
    assert len(asyncio.run(s.reminders.active("anna"))) == 1
    check_window(
        c,
        "ASSIST-MAIL-NOT-SET-UP",
        de="Sie haben Mail als Kanal gewählt, aber in dieser Installation",
        en="You chose mail as your channel, but no mail exit is set up",
        typed="Erinnere mich übermorgen um 9 an den Anruf beim Amt.",
        href="https://portal.example.org/me/notifications?from=assistant:home:-",
    )


@pytest.mark.req("AR-15")
@pytest.mark.parametrize(
    "delivery",
    [
        Delivery(),
        Delivery(prefs=Chosen(CHAT, NONE)),
    ],
)
def test_without_mail_as_her_channel_no_message_follows(delivery: Delivery) -> None:
    c, _, _ = client(delivery=delivery)
    assert c.post("/chat/reminders", headers=as_(), data=_reminder_form()).status_code == 303
    assert "pk-error" not in c.get("/chat/lines", headers=as_()).text


# --- case 7: limit of open reminders ----------------------------------------------


def _full(s: Installation) -> None:
    at = datetime.now(UTC) + timedelta(days=1)
    asyncio.run(s.reminders.create("anna", "Schon da", at, "Europe/Berlin", max_active=1))


@pytest.mark.req("AR-15", "AR-18")
def test_ass_46_a3_case_7_the_limit_of_open_reminders_has_its_own_message() -> None:
    """ASS-46-A3 case 7: a reminder wish at the limit gives the message, never a card."""
    c, s, _ = client(reminders_max_active=1, platform=platform())
    _full(s)
    typed = "Erinnere mich morgen um 9 an den Anruf."
    r = c.post("/chat", headers=fragment(), data={"csrf": TOKEN, "text": typed})
    assert r.status_code == 200 and re.search(r'<div id="as-cards"[^>]*></div>', r.text)
    check_window(
        c,
        "ASSIST-REMINDER-LIMIT-REACHED",
        de="Sie haben die Höchstzahl von 1 offenen Erinnerungen erreicht.",
        en="You have reached the highest number of 1 open reminders.",
        typed=typed,
        href="https://portal.example.org/me/reminders?from=assistant:home:-",
    )
    assert len(asyncio.run(s.reminders.active("anna"))) == 1


@pytest.mark.req("AR-15")
def test_the_limit_on_saving_the_card_keeps_the_typed_values_and_says_why() -> None:
    c, s, _ = client(reminders_max_active=1)
    _full(s)
    r = c.post("/chat/reminders", headers=as_(), data=_reminder_form("Neu dazu"))
    assert r.status_code == 409
    # The values stay in the card's fields; the message stands in the conversation.
    assert 'value="Neu dazu"' in r.text
    assert 'data-as-code="ASSIST-REMINDER-LIMIT-REACHED"' in r.text
    assert len(asyncio.run(s.reminders.active("anna"))) == 1


# --- case 8: blocked topic when remembering ---------------------------------------


@pytest.mark.req("AR-15", "AR-18", "FA-53")
def test_ass_46_a3_case_8_a_blocked_topic_has_its_own_message() -> None:
    """ASS-46-A3 case 8: remembering a blocked topic names the topic, never the text."""
    setup = Setup(remember("Ich habe Diabetes und brauche mittags eine Pause."))
    setup.say("Behalt das bitte im Kopf.")
    o = coded(setup.out, "ASSIST-MEMORY-TOPIC-BLOCKED")
    assert o.params == {"topic": "Gesundheit"} and not o.card
    c, _, _ = client()
    typed = "Merk dir, dass ich Diabetes habe."
    ask_window(c, typed)
    for sent in setup.out:
        assert deliver(c, replace(sent, room=WINDOW)) == 200
    check_window(
        c,
        "ASSIST-MEMORY-TOPIC-BLOCKED",
        de="Assistant merkt sich nichts über Gesundheit.",
        en="Assistant remembers nothing about Gesundheit.",
        typed=typed,
    )
    assert "Diabetes habe.</div>" in c.get("/chat/lines", headers=as_()).text
    assert "Diabetes" not in _block(c.get("/chat/lines", headers=as_()).text)


# --- placeholders ------------------------------------------------------------------


@pytest.mark.req("AR-15", "SE-56")
def test_a_value_with_markup_is_shown_escaped() -> None:
    c, _, _ = client()
    ask_window(c)
    o = Outgoing(
        WINDOW, "x", "k-1", "ASSIST-INTEGRATION-STOPPED", params={"integration": "<b>Akten</b>"}
    )
    assert deliver(c, o) == 200
    html = c.get("/chat/lines", headers=as_()).text
    assert "„&lt;b&gt;Akten&lt;/b&gt;“" in html and "<b>Akten" not in html


@pytest.mark.req("AR-15")
@pytest.mark.parametrize(
    "params",
    [
        {},
        {"integration": ""},
        {"integration": "Akten", "topic": "Gesundheit"},
        {"integration": "{contact}"},
        {"integration": "Ak\u200bten"},
        {"integration": "x" * 81},
        {"n": "3"},
    ],
)
def test_a_send_with_missing_or_bad_values_leaves_no_line(params: dict[str, Any]) -> None:
    c, s, _ = client()
    ask_window(c)
    o = Outgoing(WINDOW, "x", "k-1", "ASSIST-INTEGRATION-STOPPED", params=params)
    assert deliver(c, o) == 422
    assert "pk-error" not in c.get("/chat/lines", headers=as_()).text


@pytest.mark.req("AR-15")
def test_a_missing_placeholder_value_fails_the_render() -> None:
    with pytest.raises(states.StatesError):
        states.message("ASSIST-INTEGRATION-STOPPED", "de", "c0ffee-60")
    with pytest.raises(states.StatesError):
        states.message("ASSIST-REMINDER-LIMIT-REACHED", "en", "c0ffee-60", params={"n": "x"})
    with pytest.raises(states.StatesError):
        states.line_body("ASSIST-MEMORY-TOPIC-BLOCKED", "c0ffee-60")
    with pytest.raises(states.StatesError):
        states.line_body("ASSIST-STOPPED", "c0ffee-60", {"topic": "Gesundheit"})
    m = states.message("ASSIST-REMINDER-LIMIT-REACHED", "de", "c0ffee-60", params={"n": "25"})
    assert m.what == "Sie haben die Höchstzahl von 25 offenen Erinnerungen erreicht."


@pytest.mark.req("AR-15")
def test_a_line_keeps_code_reference_and_values_and_reads_them_back() -> None:
    body = states.line_body("ASSIST-MEMORY-TOPIC-BLOCKED", "c0ffee-60", {"topic": "Privatleben"})
    assert states.parse_line(body) == (
        "ASSIST-MEMORY-TOPIC-BLOCKED",
        "c0ffee-60",
        {"topic": "Privatleben"},
    )
    # A line of an older version without values still reads.
    assert states.parse_line("ASSIST-STOPPED c0ffee-60") == ("ASSIST-STOPPED", "c0ffee-60", {})
    # A stored line whose values do not fit its code reads as nothing.
    assert states.parse_line("ASSIST-MEMORY-TOPIC-BLOCKED c0ffee-60") is None


@pytest.mark.req("AR-15")
def test_no_template_of_the_catalogues_takes_a_value_from_the_model() -> None:
    """Every placeholder of the module's texts is one of the server-side values."""
    for lang in states.LANGUAGES:
        for code in states.module_codes():
            assert states.placeholders(code) <= {"contact", *states.VALUES}, (lang, code)
    assert set(states.VALUES) == {"integration", "topic", "n"}
