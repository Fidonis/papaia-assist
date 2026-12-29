"""Delivery by the person's preference (F-ASS-15; ASS-16, ASS-17, ASS-42).

The preference comes from the personal area of the platform; quiet hours hold
every channel; the fallback channel follows once when the first delivery was
not opened; a mail carries the person's text and a link only; a linked source
the person can no longer open is never shown, not even by its title.
"""

from __future__ import annotations

import asyncio
import base64
import json
import os
from collections.abc import Coroutine
from datetime import UTC, datetime, timedelta
from email.message import EmailMessage
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs
from zoneinfo import ZoneInfo

import httpx
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
from papaia_kit.ui.mail import render_notification

from app.channels.web import MemoryWebChat
from app.core.delivery import (
    CHAT_ONLY,
    Delivery,
    MailError,
    MailSettings,
    MemoryAddresses,
    Prefs,
    PrefsError,
    Ref,
    compose_mail,
    mail_settings,
    parse_prefs,
    parse_refs,
    plain_text,
    quiet_end,
)
from app.core.reminders import Job, MemoryReminders, Outcome, deliver
from app.services.main import delivery_settings
from app.services.notify import HttpPrefs

BERLIN = ZoneInfo("Europe/Berlin")
# Friday 20 November 2026, 22:00 in Berlin.
EVENING = datetime(2026, 11, 20, 21, 0, tzinfo=UTC)
DOC = Ref("paperless", "document", "4711")
SETTINGS = MailSettings(
    sender_name="Café Müller",
    sender_address="noreply@example.org",
    chat_url="https://assistant.example.org/chat",
    notifications_url="https://me.example.org/notifications",
)
QUIET = {
    "enabled": True,
    "start": "18:00",
    "end": "08:00",
    "days": list(("mo", "di", "mi", "do", "fr", "sa", "so")),
}
QUIET_OFF = {**QUIET, "enabled": False}


def _run[T](coro: Coroutine[Any, Any, T]) -> T:
    return asyncio.run(coro)


def _doc(**changes: Any) -> dict[str, Any]:
    return {
        "preferred_channel": "chat_window",
        "fallback_channel": "mail",
        "fallback_after": 10,
        "quiet_hours": QUIET_OFF,
        "time_zone": "Europe/Berlin",
        **changes,
    }


class FixedPrefs:
    def __init__(self, doc: dict[str, Any] | None = None) -> None:
        self.doc = doc or _doc()
        self.asked: list[str] = []

    async def prefs(self, person: str) -> Prefs:
        self.asked.append(person)
        return parse_prefs(self.doc)


class Outbox:
    def __init__(self, *, broken: bool = False) -> None:
        self.sent: list[EmailMessage] = []
        self.broken = broken

    async def send(self, mail: EmailMessage) -> None:
        if self.broken:
            raise MailError("relay stopped")
        self.sent.append(mail)


class Rights:
    """Which sources each person may open now; a revoked right is simply missing."""

    def __init__(self, open_to: dict[str, set[Ref]]) -> None:
        self.open_to = open_to

    async def link(self, person: str, ref: Ref) -> str | None:
        if ref in self.open_to.get(person, set()):
            return f"https://archive.example.org/{ref.resource_type}/{ref.resource_id}"
        return None


async def _free(owner: str) -> bool:
    del owner
    return False


class Stage:
    def __init__(
        self,
        doc: dict[str, Any] | None = None,
        *,
        mail: bool = True,
        broken: bool = False,
        rights: Rights | None = None,
    ) -> None:
        self.store, self.chat = MemoryReminders(), MemoryWebChat()
        self.outbox = Outbox(broken=broken)
        self.prefs = FixedPrefs(doc)
        self.audit: list[tuple[str, str]] = []
        self.delivery = Delivery(
            prefs=self.prefs,
            mailer=self.outbox if mail else None,
            addresses=MemoryAddresses({"anna": "anna@example.org"}) if mail else None,
            mail=SETTINGS if mail else None,
            refs=rights,
        )

    def remind(
        self, due: datetime, text: str = "Rechnung Y prüfen", refs: tuple[Ref, ...] = ()
    ) -> str:
        r = _run(self.store.create("anna", text, due, "Europe/Berlin", max_active=10, refs=refs))
        return r.id

    def tick(self, now: datetime) -> list[Outcome]:
        outcomes: list[Outcome] = []

        async def send(job: Job) -> bool:
            outcome = await deliver(
                self.store,
                self.chat,
                job,
                now=now,
                stopped=_free,
                delivery=self.delivery,
                delivered_to=lambda owner, channel: self.audit.append((owner, channel)),
            )
            outcomes.append(outcome)
            return outcome not in ("early", "stopped")

        _run(self.store.fire_due(now, send))
        return outcomes

    def lines(self) -> list[str]:
        return [ln.text for ln in _run(self.chat.lines("anna"))]

    def mails(self) -> list[str]:
        return [plain_text(m) for m in self.outbox.sent]


# --- quiet hours ---------------------------------------------------------------


@pytest.mark.req("FA-07")
def test_quiet_hours_hold_every_channel_and_deliver_once_at_their_end_with_the_due_time() -> None:
    # ASS-16-A3: quiet 18:00 to 08:00, due 22:00; clock to 07:59, then 08:01.
    stage = Stage(_doc(quiet_hours=QUIET, preferred_channel="mail", fallback_channel="none"))
    stage.remind(EVENING)
    assert stage.tick(EVENING) == ["deferred"]
    morning = datetime(2026, 11, 21, 7, 0, tzinfo=UTC)  # 08:00 in Berlin
    assert stage.tick(morning - timedelta(minutes=1)) == []
    assert stage.lines() == [] and stage.outbox.sent == []
    assert stage.tick(morning + timedelta(minutes=1)) == ["delivered"]
    assert len(stage.outbox.sent) == 1 and stage.lines() == []
    body = stage.mails()[0]
    assert "Verspätet zugestellt; fällig war 20.11.2026, 22:00 Uhr." in body
    assert stage.tick(morning + timedelta(hours=2)) == []
    assert len(stage.outbox.sent) == 1


@pytest.mark.req("FA-07")
def test_outside_quiet_hours_the_reminder_goes_out_at_its_due_time() -> None:
    stage = Stage(_doc(quiet_hours={**QUIET, "start": "23:00", "end": "06:00"}))
    stage.remind(EVENING)
    assert stage.tick(EVENING) == ["delivered"]
    assert stage.lines() == ["Erinnerung: Rechnung Y prüfen"]


@pytest.mark.req("FA-07")
@pytest.mark.parametrize(
    ("local", "days", "end"),
    [
        (datetime(2026, 11, 20, 22, 0), ["fr"], datetime(2026, 11, 21, 8, 0)),
        (datetime(2026, 11, 21, 7, 59), ["fr"], datetime(2026, 11, 21, 8, 0)),
        (datetime(2026, 11, 21, 22, 0), ["fr"], None),  # Saturday evening: not listed
        (datetime(2026, 11, 20, 17, 59), ["fr"], None),
        (datetime(2026, 11, 21, 8, 0), ["fr"], None),
    ],
)
def test_quiet_hours_start_on_the_listed_days_and_run_into_the_next_morning(
    local: datetime, days: list[str], end: datetime | None
) -> None:
    prefs = parse_prefs(_doc(quiet_hours={**QUIET, "days": days}))
    moment = local.replace(tzinfo=BERLIN)
    found = quiet_end(moment, prefs, BERLIN)
    assert found == (None if end is None else end.replace(tzinfo=BERLIN))


def test_quiet_hours_within_one_day_end_on_the_same_day() -> None:
    prefs = parse_prefs(_doc(quiet_hours={**QUIET, "start": "12:00", "end": "13:30"}))
    noon = datetime(2026, 11, 20, 12, 15, tzinfo=BERLIN)
    assert quiet_end(noon, prefs, BERLIN) == datetime(2026, 11, 20, 13, 30, tzinfo=BERLIN)
    assert quiet_end(noon + timedelta(hours=2), prefs, BERLIN) is None


# --- preferred and fallback channel ----------------------------------------------


@pytest.mark.req("FA-63")
def test_not_opened_in_the_chat_window_gives_exactly_one_mail_after_the_waiting_time() -> None:
    # ASS-16-A1: chat window first, then mail after 10 minutes; check clock + 11 minutes.
    stage = Stage()
    stage.remind(EVENING)
    assert stage.tick(EVENING) == ["delivered"]
    assert stage.lines() == ["Erinnerung: Rechnung Y prüfen"] and stage.outbox.sent == []
    assert stage.tick(EVENING + timedelta(minutes=9)) == []
    assert stage.tick(EVENING + timedelta(minutes=11)) == ["delivered"]
    assert len(stage.outbox.sent) == 1
    assert stage.audit == [("anna", "chat"), ("anna", "mail")]
    assert stage.tick(EVENING + timedelta(hours=3)) == []
    assert len(stage.outbox.sent) == 1


@pytest.mark.req("FA-63")
def test_opened_within_the_waiting_time_gives_no_mail() -> None:
    # ASS-16-A2.
    stage = Stage()
    rid = stage.remind(EVENING)
    stage.tick(EVENING)
    _run(stage.store.opened("anna", {rid: EVENING}, EVENING + timedelta(minutes=3)))
    assert stage.tick(EVENING + timedelta(minutes=11)) == ["settled"]
    assert stage.outbox.sent == []


@pytest.mark.req("FA-63")
def test_after_confirmation_nothing_more_is_delivered() -> None:
    # ASS-16-A1, last part: "nach Bestätigung keine weitere Zustellung".
    from app.core.reminders import act  # noqa: PLC0415

    stage = Stage()
    rid = stage.remind(EVENING)
    stage.tick(EVENING)
    r = _run(stage.store.get("anna", rid))
    assert r is not None
    _run(
        act(
            stage.store,
            "anna",
            rid,
            "done",
            version=r.version,
            now=EVENING + timedelta(minutes=2),
        )
    )
    assert stage.tick(EVENING + timedelta(minutes=11)) == []
    assert stage.outbox.sent == []


@pytest.mark.req("FA-63")
def test_with_mail_first_the_first_delivery_is_a_mail() -> None:
    # ASS-16-A4.
    stage = Stage(_doc(preferred_channel="mail", fallback_channel="chat_window"))
    stage.remind(EVENING)
    assert stage.tick(EVENING) == ["delivered"]
    assert len(stage.outbox.sent) == 1 and stage.lines() == []
    # Unopened, the chat window follows once as fallback.
    assert stage.tick(EVENING + timedelta(minutes=11)) == ["delivered"]
    assert stage.lines() == ["Erinnerung: Rechnung Y prüfen"]


@pytest.mark.req("FA-63")
def test_without_a_mail_relay_mail_is_never_a_channel_and_the_chat_window_takes_it() -> None:
    # ASS-16-A6.
    stage = Stage(_doc(preferred_channel="mail", fallback_channel="chat_window"), mail=False)
    stage.remind(EVENING)
    assert stage.tick(EVENING) == ["delivered"]
    assert stage.lines() == ["Erinnerung: Rechnung Y prüfen"]
    assert stage.tick(EVENING + timedelta(hours=1)) == []


@pytest.mark.req("FA-63")
def test_a_stopped_relay_passes_the_reminder_to_the_fallback_channel_at_once() -> None:
    # PLT-84-A6 (Ä-14): preferred channel unreachable -> fallback within 120 s.
    stage = Stage(_doc(preferred_channel="mail", fallback_channel="chat_window"), broken=True)
    stage.remind(EVENING)
    assert stage.tick(EVENING) == ["delivered"]
    assert stage.lines() == ["Erinnerung: Rechnung Y prüfen"]
    assert stage.audit == [("anna", "chat")]
    assert stage.tick(EVENING + timedelta(hours=1)) == []


@pytest.mark.req("FA-63")
def test_an_unreadable_preference_delivers_to_the_chat_window_only() -> None:
    class Broken:
        async def prefs(self, person: str) -> Prefs:
            raise PrefsError("unreachable")

    outbox = Outbox()
    delivery = Delivery(
        prefs=Broken(),
        mailer=outbox,
        addresses=MemoryAddresses({"anna": "anna@example.org"}),
        mail=SETTINGS,
    )
    assert _run(delivery.prefs_of("anna")) == CHAT_ONLY


@pytest.mark.parametrize(
    "doc",
    [
        {**_doc(), "locale": "de"},
        {k: v for k, v in _doc().items() if k != "time_zone"},
        _doc(preferred_channel="sms"),
        _doc(preferred_channel="mail", fallback_channel="mail"),
        _doc(fallback_after=7),
        _doc(fallback_after=True),
        _doc(time_zone="Mars/Olympus"),
        _doc(quiet_hours={**QUIET, "start": "25:00"}),
        _doc(quiet_hours={**QUIET, "days": ["mo", "mo"]}),
        _doc(quiet_hours={**QUIET, "extra": 1}),
        [],
    ],
)
def test_a_preference_that_is_not_exactly_the_five_fields_is_refused(doc: object) -> None:
    with pytest.raises(PrefsError):
        parse_prefs(doc)


# --- references instead of contents ------------------------------------------------


@pytest.mark.req("FA-41", "SE-13")
def test_a_revoked_right_blocks_the_source_and_shows_the_fixed_notice_only() -> None:
    # ASS-17-A2: the text of the person and the fixed notice; neither title nor mark.
    stage = Stage(rights=Rights({"anna": set()}))
    stage.remind(EVENING, refs=(DOC,))
    stage.tick(EVENING)
    (line,) = stage.lines()
    assert line == (
        "Erinnerung: Rechnung Y prüfen\nEine verknüpfte Quelle ist für Sie nicht mehr zugänglich."
    )
    assert "4711" not in line and "archive" not in line


@pytest.mark.req("FA-41")
def test_a_source_still_open_to_the_person_is_shown_by_its_link() -> None:
    # ASS-17-A3, the part of delivery: the link, checked with the person's rights now.
    stage = Stage(rights=Rights({"anna": {DOC}}))
    stage.remind(EVENING, refs=(DOC,))
    stage.tick(EVENING)
    assert stage.lines() == [
        "Erinnerung: Rechnung Y prüfen\nVerknüpfte Quelle: https://archive.example.org/document/4711"
    ]


@pytest.mark.req("FA-41")
def test_without_a_check_of_the_source_it_counts_as_closed() -> None:
    stage = Stage()
    stage.remind(EVENING, refs=(DOC,))
    stage.tick(EVENING)
    assert stage.lines()[0].endswith("nicht mehr zugänglich.")


@pytest.mark.req("FA-41", "SE-13")
def test_the_mail_carries_the_text_of_the_person_and_a_link_only() -> None:
    # ASS-17-A4, ASS-42-A3, ASS-42-A6, Ä-32: the installation as sender name,
    # subject "Erinnerung: <Text>", first line "Aus Assistant", one link into the
    # conversation, the reason and the way to the notifications in My area;
    # marked as automatic, no source, no attachment.
    stage = Stage(
        _doc(preferred_channel="mail", fallback_channel="none"), rights=Rights({"anna": {DOC}})
    )
    stage.remind(EVENING, refs=(DOC,))
    stage.tick(EVENING)
    (mail,) = stage.outbox.sent
    assert mail["From"] == "Café Müller <noreply@example.org>"
    assert mail["To"] == "anna@example.org"
    assert mail["Subject"] == "Erinnerung: Rechnung Y prüfen"
    assert mail["Auto-Submitted"] == "auto-generated"
    assert [p.get_content_type() for p in mail.iter_parts()] == ["text/plain", "text/html"]
    assert not [p for p in mail.walk() if p.get_content_disposition() == "attachment"]
    lines = plain_text(mail).splitlines()
    assert lines[0] == "Aus Assistant"
    assert lines[2] == "Rechnung Y prüfen"
    assert "Öffnen: https://assistant.example.org/chat" in lines
    assert lines[-3:] == [
        "Café Müller",
        "Sie erhalten diese Mail aus Assistant, weil Sie Benachrichtigungen per Mail erhalten.",
        "Benachrichtigungen in Mein Bereich ändern: https://me.example.org/notifications",
    ]
    for part in mail.iter_parts():
        body = str(part.get_content())
        for leak in ("4711", "paperless", "archive.example.org", "document"):
            assert leak not in body and leak not in str(mail["Subject"])


@pytest.mark.req("FA-41")
@pytest.mark.parametrize("lang", ["de", "en"])
def test_the_mail_is_the_kits_one_template_for_every_module(lang: str) -> None:
    # ASS-42-A6: sender name, subject, both parts and footer are what the kit's
    # template renders for this reminder; Flow's task mail comes from the same one.
    mail = compose_mail(
        SETTINGS,
        "anna@example.org",
        text="Rechnung Y prüfen",
        due_at=EVENING,
        zone=BERLIN,
        late="",
        lang=lang,
        now=EVENING,
    )
    lines = plain_text(mail).splitlines()
    due = lines[3]
    note = render_notification(
        {
            "lang": lang,
            "kind": "reminder",
            "title": "Rechnung Y prüfen",
            "module": "Assistant",
            "installation": "Café Müller",
            "object_url": "https://assistant.example.org/chat",
            "notifications_url": "https://me.example.org/notifications",
            "body": [due],
        }
    )
    assert str(mail["Subject"]) == note.subject
    assert mail["From"].addresses[0].display_name == note.sender_name == "Café Müller"
    assert plain_text(mail) == note.text
    html = mail.get_body(preferencelist=("html",))
    assert html is not None and str(html.get_content()) == note.html
    assert str(mail["Subject"]).startswith("Erinnerung: " if lang == "de" else "Reminder: ")


def test_a_text_with_line_breaks_or_hidden_characters_becomes_one_line() -> None:
    mail = compose_mail(
        SETTINGS,
        "anna@example.org",
        text="Rechnung\nY\u200b prüfen\r\nBcc: x@example.org",
        due_at=EVENING,
        zone=BERLIN,
        late="",
        lang="de",
        now=EVENING,
    )
    assert mail["Subject"] == "Erinnerung: Rechnung Y prüfen Bcc: x@example.org"
    assert mail["Bcc"] is None


def test_mail_settings_the_template_cannot_take_are_refused_at_start() -> None:
    ok = mail_settings(
        "Café Müller", "noreply@example.org", SETTINGS.chat_url, SETTINGS.notifications_url
    )
    assert ok == SETTINGS
    for chat, notifications in (
        ("http://assistant.example.org/chat", SETTINGS.notifications_url),
        (SETTINGS.chat_url, ""),
    ):
        with pytest.raises(ValueError, match="url"):
            mail_settings("Café Müller", "noreply@example.org", chat, notifications)


def test_the_subject_takes_the_first_sixty_characters_of_the_text() -> None:
    text = "x" * 70
    mail = compose_mail(
        SETTINGS,
        "anna@example.org",
        text=text,
        due_at=EVENING,
        zone=BERLIN,
        late="",
        lang="de",
        now=EVENING,
    )
    assert mail["Subject"] == "Erinnerung: " + "x" * 60
    # The whole text is the first sentence of the mail.
    assert "x" * 70 in plain_text(mail).splitlines()


@pytest.mark.parametrize(
    "value",
    [
        [{"catalog_id": "paperless", "resource_type": "document"}],
        [
            {
                "catalog_id": "paperless",
                "resource_type": "document",
                "resource_id": "1",
                "title": "x",
            }
        ],
        [{"catalog_id": "Paperless!", "resource_type": "document", "resource_id": "1"}],
        [{"catalog_id": "p", "resource_type": "document", "resource_id": str(i)} for i in range(4)],
        [DOC.to_json(), DOC.to_json()],
        "paperless:4711",
    ],
)
def test_a_reference_is_exactly_its_three_parts_and_at_most_three(value: object) -> None:
    # ASS-17-A1: a reminder keeps a linked source as its reference only; a title
    # or any other field is refused, so nothing of the document is stored.
    with pytest.raises(ValueError, match="refs"):
        parse_refs(value)


# --- reading the preference ------------------------------------------------------


ISSUER = "https://id.example.org/realms/papaia"


def _account_key(path: Path) -> str:
    """A new key of the account at `path`, as the core writes it."""
    pem = ec.generate_private_key(ec.SECP256R1()).private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    )
    fresh = path.with_suffix(".new")
    fresh.write_bytes(pem)
    fresh.chmod(0o600)
    fresh.replace(path)
    return str(path)


def _part(assertion: str, index: int) -> dict[str, Any]:
    raw = assertion.split(".")[index]
    doc = json.loads(base64.urlsafe_b64decode(raw + "=" * (-len(raw) % 4)))
    assert isinstance(doc, dict)
    return doc


def test_the_preference_is_read_as_the_notify_account_with_the_five_fields_and_kept_300_s(
    tmp_path: Path,
) -> None:
    # ASS-16-A5: the assistant keeps no preference of its own and reads the one of
    # the platform, which Flow follows too: one order and one quiet time for both.
    calls: list[httpx.Request] = []
    now = [1000.0]

    def handle(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        if request.url.path.endswith("/token"):
            form = {k: v[0] for k, v in parse_qs(request.content.decode()).items()}
            assert form["grant_type"] == "client_credentials"
            # The store takes only tokens for its own audience.
            assert form["scope"] == "aud-papaia-prefs"
            assert "client_secret" not in form
            claims = _part(form["client_assertion"], 1)
            assert claims["iss"] == claims["sub"] == "svc-assist-notify"
            assert claims["aud"] == ISSUER
            return httpx.Response(200, json={"access_token": "tok", "expires_in": 3600})
        return httpx.Response(200, json=_doc(preferred_channel="mail", fallback_channel="none"))

    prefs = HttpPrefs(
        httpx.AsyncClient(transport=httpx.MockTransport(handle)),
        base_url="https://me.example.org",
        token_url="https://id.example.org/token",
        issuer=ISSUER,
        client_id="svc-assist-notify",
        key_file=_account_key(tmp_path / "private-key.pem"),
        clock=lambda: now[0],
    )
    first = _run(prefs.prefs("anna"))
    assert first.preferred == "mail" and first.fallback == "none"
    read = calls[-1]
    assert read.url.path == "/api/v1/preferences/anna"
    assert read.url.params["fields"] == (
        "preferred_channel,fallback_channel,fallback_after,quiet_hours,time_zone"
    )
    assert read.headers["Authorization"] == "Bearer tok"
    now[0] += 299
    _run(prefs.prefs("anna"))
    assert len(calls) == 2
    now[0] += 2
    _run(prefs.prefs("anna"))
    assert len(calls) == 3


def test_the_key_of_the_account_may_come_later_and_change_without_a_restart(
    tmp_path: Path,
) -> None:
    # The core makes the key with the realm sync after the first start and replaces
    # it at a rotation. Without a key nothing is asked of the identity provider.
    kids: list[str] = []
    now = [1000.0]

    def handle(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/token"):
            form = parse_qs(request.content.decode())
            kids.append(_part(form["client_assertion"][0], 0)["kid"])
            return httpx.Response(200, json={"access_token": "tok", "expires_in": 60})
        return httpx.Response(200, json=_doc())

    path = tmp_path / "private-key.pem"
    prefs = HttpPrefs(
        httpx.AsyncClient(transport=httpx.MockTransport(handle)),
        base_url="https://me.example.org",
        token_url="https://id.example.org/token",
        issuer=ISSUER,
        client_id="svc-assist-notify",
        key_file=str(path),
        clock=lambda: now[0],
    )
    with pytest.raises(PrefsError, match="key"):
        _run(prefs.prefs("anna"))
    assert kids == []
    _account_key(path)
    _run(prefs.prefs("anna"))
    _account_key(path)
    now[0] += 3600
    _run(prefs.prefs("anna"))
    assert len(kids) == 2 and kids[0] != kids[1]


def test_a_refused_or_wider_answer_of_the_store_is_not_taken(tmp_path: Path) -> None:
    def handle(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/token"):
            return httpx.Response(200, json={"access_token": "tok"})
        if request.url.path.endswith("/ben"):
            return httpx.Response(403, json={"code": "forbidden_or_not_found"})
        return httpx.Response(200, json={**_doc(), "locale": "de"})

    prefs = HttpPrefs(
        httpx.AsyncClient(transport=httpx.MockTransport(handle)),
        base_url="https://me.example.org",
        token_url="https://id.example.org/token",
        issuer=ISSUER,
        client_id="svc-assist-notify",
        key_file=_account_key(tmp_path / "private-key.pem"),
    )
    for person in ("anna", "ben"):
        with pytest.raises(PrefsError):
            _run(prefs.prefs(person))


def test_a_line_of_an_earlier_delivery_does_not_open_the_latest_one() -> None:
    # A repeating reminder: yesterday's line in the chat window, today's delivery by
    # mail. Only the line of the latest delivery opens it, so the fallback follows.
    stage = Stage(_doc(preferred_channel="mail", fallback_channel="chat_window"))
    rid = _run(
        stage.store.create(
            "anna", "Tabletten", EVENING, "Europe/Berlin", recurrence="daily", max_active=10
        )
    ).id
    assert stage.tick(EVENING) == ["delivered"]
    assert stage.tick(EVENING + timedelta(minutes=11)) == ["delivered"]
    assert stage.lines() == ["Erinnerung: Tabletten"]
    tomorrow = EVENING + timedelta(days=1)
    assert stage.tick(tomorrow) == ["delivered"]
    assert len(stage.outbox.sent) == 2
    _run(stage.store.opened("anna", {rid: EVENING}, tomorrow + timedelta(minutes=2)))
    assert stage.tick(tomorrow + timedelta(minutes=11)) == ["delivered"]
    assert stage.lines() == ["Erinnerung: Tabletten", "Erinnerung: Tabletten"]
    # The line of the latest delivery does open it.
    _run(stage.store.opened("anna", {rid: tomorrow}, tomorrow + timedelta(minutes=12)))
    r = _run(stage.store.get("anna", rid))
    assert r is not None and r.opened_at == tomorrow + timedelta(minutes=12)


# --- exactly one mail ------------------------------------------------------------


class LosesTheFirstRecord(MemoryReminders):
    """Recording the delivery fails once, after the relay took the mail."""

    def __init__(self) -> None:
        super().__init__()
        self.failures = 1

    async def delivered(self, due: Any, **kw: Any) -> None:
        if self.failures:
            self.failures -= 1
            raise RuntimeError("database gone")
        await super().delivered(due, **kw)


@pytest.mark.req("FA-63")
def test_a_mail_goes_out_once_even_when_recording_its_delivery_fails_after_the_relay() -> None:
    # ASS-16-A1: exactly one mail. The due service sends the job again.
    stage = Stage(_doc(preferred_channel="mail", fallback_channel="none"))
    stage.store = LosesTheFirstRecord()
    stage.remind(EVENING)
    with pytest.raises(RuntimeError):
        stage.tick(EVENING)
    assert len(stage.outbox.sent) == 1
    assert stage.tick(EVENING + timedelta(seconds=30)) == ["delivered"]
    assert len(stage.outbox.sent) == 1
    assert stage.tick(EVENING + timedelta(hours=2)) == []
    assert len(stage.outbox.sent) == 1


def test_a_mail_the_relay_refused_may_be_sent_again_and_a_sent_one_not() -> None:
    from app.core.reminders import Due  # noqa: PLC0415

    store = MemoryReminders()
    due = Due("r" * 32, "anna", "x", EVENING, "Europe/Berlin", late=False)
    assert _run(store.mail_claim(due, EVENING)) is True
    assert _run(store.mail_claim(due, EVENING)) is False
    _run(store.mail_failed(due))
    assert _run(store.mail_claim(due, EVENING)) is True


# --- settings ----------------------------------------------------------------------


@pytest.fixture
def notify_env(monkeypatch: pytest.MonkeyPatch) -> dict[str, str]:
    monkeypatch.setenv("ASSIST_OIDC_TOKEN_URL", "https://id.example.org/token")
    monkeypatch.setenv("ASSIST_OIDC_ISSUER", ISSUER)
    monkeypatch.setenv("ASSIST_NOTIFY_CLIENT_KEY_FILE", "/run/notify/private-key.pem")
    return {
        "ASSIST_OIDC_TOKEN_URL": "https://id.example.org/token",
        "ASSIST_OIDC_ISSUER": ISSUER,
        "ASSIST_NOTIFY_CLIENT_KEY_FILE": "/run/notify/private-key.pem",
    }


def test_a_client_secret_left_over_stops_the_start(notify_env: dict[str, str]) -> None:
    env = {**notify_env, "ASSIST_PREFS_URL": "http://prefs:8080"}
    with pytest.raises(SystemExit, match="ASSIST_NOTIFY_CLIENT_SECRET"):
        delivery_settings({**env, "ASSIST_NOTIFY_CLIENT_SECRET": "s" * 32})


@pytest.mark.parametrize(
    ("url", "base"),
    [
        ("http://prefs:8080", "http://prefs:8080"),
        ("http://prefs:8080/", "http://prefs:8080"),
        ("https://prefs.example.org", "https://prefs.example.org"),
    ],
)
def test_the_store_is_reached_at_its_address_on_the_platform_network(
    notify_env: dict[str, str], url: str, base: str
) -> None:
    from app.services.main import delivery_settings  # noqa: PLC0415

    out = delivery_settings({**notify_env, "ASSIST_PREFS_URL": url})
    prefs = out["delivery"].prefs
    assert isinstance(prefs, HttpPrefs) and prefs.base_url == base


@pytest.mark.parametrize(
    "url",
    [
        "http://prefs.example.org",
        "http://10.0.0.7:8080",
        "http://[fd00::7]:8080",
        "http://user@prefs:8080",
        "http://prefs:8080?x=1",
        "ftp://prefs:8080",
        "http://:8080",
    ],
)
def test_a_plain_address_outside_the_platform_network_stops_the_start(
    notify_env: dict[str, str], url: str
) -> None:
    from app.services.main import delivery_settings  # noqa: PLC0415

    with pytest.raises(SystemExit, match="ASSIST_PREFS_URL"):
        delivery_settings({**notify_env, "ASSIST_PREFS_URL": url})


def test_under_kritis_the_store_needs_tls(notify_env: dict[str, str]) -> None:
    from app.services.main import delivery_settings  # noqa: PLC0415

    env = {**notify_env, "ASSIST_PREFS_URL": "http://prefs:8080"}
    with pytest.raises(SystemExit, match="ASSIST_PREFS_URL"):
        delivery_settings({**env, "PAPAIA_SECURITY_PROFILE": "kritis"})
    out = delivery_settings({**env, "ASSIST_PREFS_URL": "https://prefs:8443"})
    assert out["delivery"].prefs.base_url == "https://prefs:8443"


def test_mail_is_a_channel_only_with_my_area_for_the_footer(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # ASS-42-A6: the footer links to the notifications in My area; without it
    # there is no preference store to choose mail either (ASS-16-A6).
    env = {
        "ASSIST_SMTP_HOST": "smtp-relay",
        "ASSIST_MAIL_FROM": "noreply@example.org",
        "ASSIST_PUBLIC_URL": "https://assistant.example.org",
        "ASSIST_INSTALLATION_NAME": "Café Müller",
    }
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    monkeypatch.delenv("ASSIST_ME_URL", raising=False)
    assert not delivery_settings(dict(os.environ))["delivery"].mail_ready
    monkeypatch.setenv("ASSIST_ME_URL", "https://me.example.org/")
    delivery = delivery_settings(dict(os.environ))["delivery"]
    assert delivery.mail_ready
    assert delivery.mail == SETTINGS


@pytest.mark.req("FA-41")
def test_a_call_the_text_was_written_after_is_no_closed_source() -> None:
    # A tool whose catalog entry names no resource: nobody can check its call.
    call = Ref("flow-use", "find_workflows", "flow-use.find_workflows.1")
    rights = Rights({"anna": set()})
    asked: list[Ref] = []
    answer = rights.link

    async def link(person: str, ref: Ref) -> str | None:
        asked.append(ref)
        return await answer(person, ref)

    rights.link = link  # type: ignore[method-assign]
    stage = Stage(rights=rights)
    stage.remind(EVENING, refs=(call,))
    stage.tick(EVENING)
    assert stage.lines() == ["Erinnerung: Rechnung Y prüfen"] and asked == []
    # A real source beside it keeps its check and its notice.
    later = EVENING + timedelta(days=1)
    stage.remind(later, "Akte prüfen", refs=(call, DOC))
    stage.tick(later)
    assert stage.lines()[-1] == (
        "Erinnerung: Akte prüfen\nEine verknüpfte Quelle ist für Sie nicht mehr zugänglich."
    )
    assert asked == [DOC]
