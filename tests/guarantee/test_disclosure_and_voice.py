"""AI disclosure in every channel (FA-05, DS-01, DS-02) and voice messages (FA-80)."""

from __future__ import annotations

from email.message import EmailMessage
from pathlib import Path

import pytest

from app.channels.disclosure import (
    CHANNELS,
    DisclosureError,
    RoomDisclosure,
    check_display_name,
    display_name,
    mark_external_mail,
)
from app.channels.voice import VoiceInput, VoiceOff


@pytest.mark.req("FA-05", "DS-01")
@pytest.mark.parametrize("channel", CHANNELS)
@pytest.mark.parametrize("lang", ["de", "en"])
def test_display_name_carries_the_marking_in_every_channel(channel: str, lang: str) -> None:
    name = display_name("Vera", lang, channel=channel)
    check_display_name(name)
    assert name.endswith(("(KI)", "(AI)"))


@pytest.mark.req("FA-05")
@pytest.mark.parametrize("bad", ["Vera", "Vera Assistenz", "Vera (K I)", "(KI) "])
def test_configuration_without_marking_is_refused(bad: str) -> None:
    with pytest.raises(DisclosureError):
        check_display_name(bad)


@pytest.mark.req("FA-05")
@pytest.mark.sector("B-09")
def test_first_message_per_room_carries_the_notice_once() -> None:
    d = RoomDisclosure()
    assert d.prefix("!r1", "Vera", "de").startswith("Ich bin Vera, ein KI-Assistant.")
    assert d.prefix("!r1", "Vera", "de") == ""
    assert d.prefix("!r2", "Vera", "de") != ""


@pytest.mark.req("FA-05", "DS-01", "DS-02")
def test_every_mail_to_externals_carries_notice_and_header() -> None:
    m = EmailMessage()
    m["To"] = "kunde@kunde.example"
    m.set_content("Guten Tag")
    out = mark_external_mail(
        m, assistant="Vera", lang="de", internal_domains=frozenset({"firma.example"})
    )
    assert out["X-AI-Generated"] == "assistant"
    assert "KI-Assistant" in out.get_content()


@pytest.mark.req("DS-02")
def test_drafts_checked_and_sent_by_a_person_stay_without_mark() -> None:
    m = EmailMessage()
    m["To"] = "kunde@kunde.example"
    m.set_content("Guten Tag")
    out = mark_external_mail(
        m,
        assistant="Vera",
        lang="de",
        internal_domains=frozenset({"firma.example"}),
        sent_by_person=True,
    )
    assert out["X-AI-Generated"] is None


@pytest.mark.req("FA-80")
def test_without_voice_profile_a_fixed_notice_instead_of_an_error(tmp_path: Path) -> None:
    v = VoiceInput(transcribe=None, workdir=tmp_path)
    with pytest.raises(VoiceOff) as err:
        v.handle(b"RIFF....", sender="@anna:x", forwarded=False)
    assert err.value.code == "ASSIST-VOICE-OFF"


@pytest.mark.req("FA-80")
def test_transcript_counts_as_text_of_the_sender_and_audio_is_discarded(tmp_path: Path) -> None:
    v = VoiceInput(transcribe=lambda path: "Trag den Termin ein", workdir=tmp_path)
    t = v.handle(b"RIFF....", sender="@anna:x", forwarded=False)
    assert (t.text, t.sender, t.foreign) == ("Trag den Termin ein", "@anna:x", False)
    assert list(tmp_path.iterdir()) == []
    f = v.handle(b"RIFF....", sender="@anna:x", forwarded=True)
    assert f.foreign


@pytest.mark.req("FA-80")
def test_audio_is_discarded_even_when_transcription_fails(tmp_path: Path) -> None:
    def broken(path: Path) -> str:
        raise RuntimeError("model down")

    v = VoiceInput(transcribe=broken, workdir=tmp_path)
    with pytest.raises(RuntimeError):
        v.handle(b"RIFF....", sender="@anna:x", forwarded=False)
    assert list(tmp_path.iterdir()) == []
