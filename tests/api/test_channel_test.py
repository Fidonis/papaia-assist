"""Test message of My area for the chat window (F-ASS-15, MF-12; ME-07-A8).

My area asks `POST /api/v1/channels/chat_window/test` with the person's token
of the audience `assist-api`; the assistant puts one card with the fixed text
"Dies ist eine Testnachricht von <Name der Installation>." into the person's
conversation "Zugestellte Erinnerungen" and answers 202. At most 3 per person
within 10 minutes; the fourth answers 429 `ASSIST-TEST-RATE-LIMITED` and posts
nothing. Quiet hours and the preferred channel do not apply, and no mail goes
out. Every call writes one `papaia.audit/1` row without text.

Person tokens come from a stand-in verifier here; the realm's own checks
(audience, service account) run against the realm stand-in, and the count on
assist-db in `tests/live/test_channel_tests_live.py`.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from papaia_kit.audit import validate_event
from papaia_kit.halt import HaltGuard
from standins.realm import API, ISSUER, StandInRealm

from app.api.app import create_app
from app.api.auth import Caller, StaticVerifier
from app.api.state import Installation
from app.auth.audit import AuditLog
from app.auth.realm import EndedSessions, RealmVerifier, allowlist_with_own_client, realm_chain
from app.channels.web import MemoryWebChat, delivery_line
from app.core.channel_test import PATH, MemoryChannelTests
from app.core.delivery import Delivery, MemoryAddresses, Prefs, parse_prefs

from .asgi import Client

ANNA = "7f6c1a52-0d6e-4f0e-9d51-0c1f1f0a7b11"
BEN = "0b9d6c1e-52aa-4c59-8f0e-2f6a9d3c1e77"
TOKENS = {
    "t-anna": Caller(ANNA, frozenset({"assist-member"}), azp="papaia-me"),
    "t-ben": Caller(BEN, frozenset({"assist-member"}), azp="papaia-me"),
    "t-admin": Caller("erik", frozenset({"assist-admin"})),
}
NAME = "Café Müller"
CARD_DE = "Dies ist eine Testnachricht von Café Müller."
CARD_EN = "This is a test message from Café Müller."
LIMITED_DE = (
    "Sie haben gerade mehrere Testnachrichten angefordert. Es wurde keine weitere gesendet. "
    "Versuchen Sie es in 10 Minuten erneut."
)
# Friday 20 November 2026, 22:00 in Berlin: inside quiet hours 18:00 to 08:00.
EVENING = datetime(2026, 11, 20, 21, 0, tzinfo=UTC)
QUIET = {
    "enabled": True,
    "start": "18:00",
    "end": "08:00",
    "days": ["mo", "di", "mi", "do", "fr", "sa", "so"],
}
MAIL_FIRST = {
    "preferred_channel": "mail",
    "fallback_channel": "chat_window",
    "fallback_after": 10,
    "quiet_hours": QUIET,
    "time_zone": "Europe/Berlin",
}


class Clock:
    def __init__(self, now: datetime = EVENING) -> None:
        self.now = now

    def __call__(self) -> datetime:
        return self.now


class Prefer:
    """The preference store of the platform: mail first, quiet hours now."""

    def __init__(self) -> None:
        self.asked: list[str] = []

    async def prefs(self, person: str) -> Prefs:
        self.asked.append(person)
        return parse_prefs(MAIL_FIRST)


class Outbox:
    def __init__(self) -> None:
        self.sent: list[Any] = []

    async def send(self, mail: Any) -> None:
        self.sent.append(mail)


class Halted:
    def __init__(self) -> None:
        self.on = False

    def halted(self) -> bool:
        return self.on


def stack(**kw: Any) -> tuple[Client, Installation, list[dict[str, Any]]]:
    rows: list[dict[str, Any]] = []
    kw.setdefault("clock", Clock())
    s = Installation(
        chat=MemoryWebChat(), audit=AuditLog(emit=rows.append), installation_name=NAME, **kw
    )
    return Client(create_app(s, StaticVerifier(TOKENS))), s, rows


def post(c: Client, token: str, lang: str = "de", **kw: Any) -> Any:
    headers = {"Authorization": f"Bearer {token}", "Accept-Language": lang}
    headers |= kw.pop("headers", {})
    return c.post(PATH, headers=headers, **kw)


def lines(s: Installation, person: str) -> list[Any]:
    return asyncio.run(s.chat.lines(person))


def channel_rows(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [r for r in rows if r.get("operation") == "channel.test"]


@pytest.mark.req("FA-63", "AR-15")
def test_a_person_token_posts_exactly_one_card_into_her_own_conversation() -> None:
    c, s, rows = stack()
    asyncio.run(s.chat.add(BEN, "person", "Hallo", "m-ben"))
    r = post(c, "t-anna", headers={"X-Papaia-Correlation-Id": "c-test-1"})
    assert r.status_code == 202, r.text
    assert r.json() == {"code": "ASSIST-TEST-SENT"}
    assert r.headers["cache-control"] == "no-store"
    [card] = lines(s, ANNA)
    assert card.text == CARD_DE and card.sender == "assistant"
    # A delivery line: it stands unread in "Zugestellte Erinnerungen" (F-ASS-15 no. 3).
    assert delivery_line(card.key)
    assert asyncio.run(s.chat.unread(ANNA)) == [card.seq]
    # Nobody else gets anything.
    assert [ln.text for ln in lines(s, BEN)] == ["Hallo"]
    assert lines(s, "erik") == []
    [row] = channel_rows(rows)
    validate_event(row)
    assert (row["sub"], row["effect"], row["result"]) == (ANNA, "send", "allowed")
    assert row["correlation_id"] == "c-test-1" and row["azp"] == "papaia-me"


@pytest.mark.req("FA-63", "NF-11")
def test_the_card_is_in_the_language_of_the_request_and_names_the_installation() -> None:
    c, s, _ = stack()
    assert post(c, "t-anna", "en").status_code == 202
    assert post(c, "t-anna", "de-DE,de;q=0.9").status_code == 202
    assert [ln.text for ln in lines(s, ANNA)] == [CARD_EN, CARD_DE]


@pytest.mark.req("FA-63")
def test_without_a_name_of_the_installation_the_card_names_papaia() -> None:
    rows: list[dict[str, Any]] = []
    s = Installation(chat=MemoryWebChat(), audit=AuditLog(emit=rows.append))
    c = Client(create_app(s, StaticVerifier(TOKENS)))
    assert post(c, "t-anna").status_code == 202
    assert [ln.text for ln in lines(s, ANNA)] == ["Dies ist eine Testnachricht von papAIa."]


@pytest.mark.req("SE-56", "AR-15")
@pytest.mark.parametrize(
    "body",
    [
        b'{"text": "Hallo"}',
        b'{"person": "0b9d6c1e-52aa-4c59-8f0e-2f6a9d3c1e77"}',
        b'{"name": "Andere GmbH"}',
        b"[]",
        b'"x"',
        b"null",
        b"{",
        b"x" * 5000,
    ],
)
def test_any_field_or_other_body_is_refused_and_nothing_is_posted(body: bytes) -> None:
    c, s, rows = stack()
    r = post(c, "t-anna", content=body, headers={"Content-Type": "application/json"})
    assert r.status_code == 422 and r.json()["code"] == "ASSIST-API-INVALID"
    assert lines(s, ANNA) == [] and lines(s, BEN) == []
    [row] = channel_rows(rows)
    assert (row["result"], row["error_code"]) == ("denied", "ASSIST-API-INVALID")
    # A refused call is no test message: the person keeps her three.
    for _ in range(3):
        assert post(c, "t-anna").status_code == 202


@pytest.mark.req("SE-56")
def test_a_body_without_a_declared_length_is_read_only_to_the_limit() -> None:
    c, s, _ = stack()

    async def chunks() -> AsyncIterator[bytes]:
        for _ in range(100):
            yield b" " * 1000

    r = post(c, "t-anna", content=chunks())
    assert r.status_code == 422 and r.json()["code"] == "ASSIST-API-INVALID"
    assert lines(s, ANNA) == []


@pytest.mark.req("SE-56")
def test_an_empty_object_is_the_empty_body() -> None:
    c, s, _ = stack()
    assert post(c, "t-anna", json={}).status_code == 202
    assert [ln.text for ln in lines(s, ANNA)] == [CARD_DE]


@pytest.mark.req("SE-56")
def test_without_sign_in_or_the_member_role_nothing_is_posted() -> None:
    c, s, rows = stack()
    assert c.post(PATH).status_code == 401
    assert post(c, "forged").status_code == 401
    r = post(c, "t-admin")
    assert r.status_code == 403 and r.json()["code"] == "ASSIST-API-FORBIDDEN"
    assert lines(s, "erik") == [] and lines(s, ANNA) == []
    [row] = channel_rows(rows)
    assert (row["sub"], row["result"], row["error_code"]) == (
        "erik",
        "denied",
        "ASSIST-API-FORBIDDEN",
    )


@pytest.mark.req("FA-73", "NF-06")
def test_a_set_halt_of_the_platform_answers_503_and_posts_nothing() -> None:
    halt = Halted()
    halt.on = True
    c, s, rows = stack(halt=halt)
    r = post(c, "t-anna")
    assert r.status_code == 503 and r.json()["code"] == "ASSIST-TEST-STOPPED"
    assert lines(s, ANNA) == []
    [row] = channel_rows(rows)
    assert (row["result"], row["error_code"]) == ("denied", "ASSIST-TEST-STOPPED")
    # Held calls are not counted: after the halt the person has her three.
    halt.on = False
    for _ in range(3):
        assert post(c, "t-anna").status_code == 202
    assert post(c, "t-anna").status_code == 429


@pytest.mark.req("FA-73", "NF-06")
def test_the_halt_file_of_the_platform_holds_the_test_message(tmp_path: Path) -> None:
    doc = {"active": True, "since": int(time.time()), "reason": "drill", "by": "host:root"}
    (tmp_path / "halt.json").write_text(json.dumps(doc), encoding="utf-8")
    c, s, _ = stack(halt=HaltGuard(tmp_path))
    assert post(c, "t-anna").status_code == 503
    assert lines(s, ANNA) == []


@pytest.mark.req("FA-63", "AR-15")
def test_the_fourth_call_within_ten_minutes_is_refused_with_the_fixed_text() -> None:
    clock = Clock()
    c, s, rows = stack(clock=clock)
    for minute in (0, 1, 2):
        clock.now = EVENING + timedelta(minutes=minute)
        assert post(c, "t-anna").status_code == 202
    clock.now = EVENING + timedelta(minutes=9)
    r = post(c, "t-anna")
    assert r.status_code == 429
    assert r.json() == {"code": "ASSIST-TEST-RATE-LIMITED", "message": LIMITED_DE}
    # The first of the three leaves the window at minute 10.
    assert r.headers["retry-after"] == "60"
    assert len(lines(s, ANNA)) == 3
    english = post(c, "t-anna", "en")
    assert english.status_code == 429
    assert english.json()["message"] == (
        "You have just requested several test messages. No further one was sent. "
        "Try again in 10 minutes."
    )
    # Another person has her own three.
    assert post(c, "t-ben").status_code == 202
    results = [(r["sub"], r["result"], r.get("error_code")) for r in channel_rows(rows)]
    assert results == [
        (ANNA, "allowed", None),
        (ANNA, "allowed", None),
        (ANNA, "allowed", None),
        (ANNA, "denied", "ASSIST-TEST-RATE-LIMITED"),
        (ANNA, "denied", "ASSIST-TEST-RATE-LIMITED"),
        (BEN, "allowed", None),
    ]


@pytest.mark.req("FA-63")
def test_after_ten_minutes_a_test_message_is_accepted_again() -> None:
    clock = Clock()
    c, s, _ = stack(clock=clock)
    for _ in range(3):
        assert post(c, "t-anna").status_code == 202
    clock.now = EVENING + timedelta(minutes=9, seconds=59)
    assert post(c, "t-anna").status_code == 429
    clock.now = EVENING + timedelta(minutes=10)
    assert post(c, "t-anna").status_code == 202
    # The window slides: the new one counts with the next calls.
    assert post(c, "t-anna").status_code == 202
    assert post(c, "t-anna").status_code == 202
    assert post(c, "t-anna").status_code == 429
    assert len(lines(s, ANNA)) == 6


@pytest.mark.req("FA-63")
def test_the_count_survives_a_restart_of_the_app_on_the_same_store() -> None:
    clock = Clock()
    store = MemoryChannelTests()
    c, _, _ = stack(clock=clock, channel_tests=store)
    for _ in range(3):
        assert post(c, "t-anna").status_code == 202
    # A new process of assist-api on the same database.
    again, s, _ = stack(clock=clock, channel_tests=store)
    assert post(again, "t-anna").status_code == 429
    assert lines(s, ANNA) == []


@pytest.mark.req("FA-07", "FA-63")
def test_quiet_hours_and_mail_first_do_not_apply_and_no_mail_goes_out() -> None:
    prefs, outbox = Prefer(), Outbox()
    delivery = Delivery(
        prefs=prefs,
        mailer=outbox,
        addresses=MemoryAddresses({ANNA: "anna@example.org"}),
    )
    c, s, _ = stack(delivery=delivery)
    assert asyncio.run(delivery.prefs_of(ANNA)).quiet is not None
    prefs.asked.clear()
    assert post(c, "t-anna").status_code == 202
    assert [ln.text for ln in lines(s, ANNA)] == [CARD_DE]
    assert outbox.sent == [] and prefs.asked == []


@pytest.mark.req("SE-56", "OP-07")
def test_audit_rows_and_logs_carry_no_text(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    c, s, rows = stack()
    for _ in range(4):
        post(c, "t-anna")
    post(c, "t-anna", content=b'{"text": "Geheimtext"}')
    texts = json.dumps(rows, ensure_ascii=False) + caplog.text + repr(s.spans)
    for word in ("Testnachricht", "test message", NAME, "Müller", "Geheimtext", "Bearer"):
        assert word not in texts
    assert len(channel_rows(rows)) == 5
    for row in channel_rows(rows):
        assert row["format"] == "papaia.audit/1" and row["correlation_id"]
        assert set(row.get("detail", {})) <= {"objects", "count"}


# -- the realm's own checks ------------------------------------------------------


class Realm:
    """assist-api with the realm stand-in: one audience, persons only."""

    def __init__(self) -> None:
        self.realm = StandInRealm()
        self.rows: list[dict[str, Any]] = []
        audit = AuditLog(emit=self.rows.append)
        document = {"version": 1, "audiences": {API: {"papaia-me": ["read", "write"]}}}
        chain = realm_chain(
            ISSUER,
            self.realm.keys(),
            allowlist=allowlist_with_own_client(document, own_client=API),
            revocations=lambda: None,
            audit=audit,
        )
        self.state = Installation(chat=MemoryWebChat(), audit=audit, installation_name=NAME)
        verifier = RealmVerifier(chain, ended=EndedSessions())
        self.client = Client(create_app(self.state, verifier))

    def post(self, token: str) -> Any:
        return self.client.post(PATH, headers={"Authorization": f"Bearer {token}"})

    def service_token(self, client_id: str) -> str:
        now = int(time.time())
        return self.realm.sign(
            {
                "iss": ISSUER,
                "sub": f"service-account-{client_id}",
                "aud": API,
                "azp": client_id,
                "typ": "Bearer",
                "iat": now,
                "exp": now + 300,
                "roles": ["assist-member"],
            }
        )


@pytest.mark.req("SE-56")
def test_my_area_with_the_person_token_of_the_audience_posts_the_card() -> None:
    r = Realm()
    token = r.realm.token(ANNA, azp="papaia-me")
    assert r.post(token).status_code == 202
    assert [ln.text for ln in lines(r.state, ANNA)] == [CARD_DE]


@pytest.mark.req("SE-56")
def test_a_token_of_another_audience_or_a_service_account_posts_nothing() -> None:
    r = Realm()
    other = r.realm.token(ANNA, aud="papaia-prefs", azp="papaia-me")
    two = r.realm.token(ANNA, aud=[API, "papaia-prefs"], azp="papaia-me")
    foreign = r.realm.token(ANNA, azp="papaia-studio-gateway")
    for token in (other, two, foreign, r.service_token("svc-assist-notify")):
        assert r.post(token).status_code in (401, 403)
    assert lines(r.state, ANNA) == []
    assert not [row for row in r.rows if row.get("operation") == "channel.test"]
    assert all(row["result"] == "denied" for row in r.rows)
