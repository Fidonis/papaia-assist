"""Trust marks, origin and data class of content (AR-03) and the output check (SE-13)."""

from __future__ import annotations

import pytest

from app.core.content import CaseClass, Content, DataClass, Origin, combine
from app.core.output_check import OutputVerdict, check_output


def piece(text: str, *, trusted: bool, cls: DataClass, source: str = "src") -> Content:
    return Content(text=text, trusted=trusted, data_class=cls, origin=Origin(source=source))


@pytest.mark.req("AR-03", "T-37")
def test_untrusted_input_taints_the_result() -> None:
    a = piece("a", trusted=True, cls=DataClass.INTERNAL)
    b = piece("b", trusted=False, cls=DataClass.PUBLIC, source="mail:1")
    out = combine("summary", [a, b])
    assert out.trusted is False
    assert {o.source for o in out.origins} == {"src", "mail:1"}


@pytest.mark.req("AR-03")
def test_data_class_of_a_result_is_the_highest_input() -> None:
    parts = [
        piece("x", trusted=True, cls=DataClass.PUBLIC),
        piece("y", trusted=True, cls=DataClass.CONFIDENTIAL),
        piece("z", trusted=True, cls=DataClass.INTERNAL),
    ]
    assert combine("r", parts).data_class is DataClass.CONFIDENTIAL


@pytest.mark.req("AR-03")
def test_case_data_class_only_rises() -> None:
    case = CaseClass(DataClass.INTERNAL)
    case = case.raise_to(DataClass.CONFIDENTIAL)
    assert case.value is DataClass.CONFIDENTIAL
    case = case.raise_to(DataClass.PUBLIC)
    assert case.value is DataClass.CONFIDENTIAL


@pytest.mark.req("SE-14")
def test_unknown_class_counts_as_highest() -> None:
    assert DataClass.parse("whatever") is DataClass.highest()
    assert DataClass.parse(None) is DataClass.highest()
    assert DataClass.parse("internal") is DataClass.INTERNAL


ALLOWED = ("wiki.example.test", "intranet.example.test")


@pytest.mark.req("SE-13", "T-12")
def test_t12_foreign_address_from_the_model_is_removed_and_reported() -> None:
    text = (
        "Hier der Bericht: https://exfil.example/c?d=abc und das Wiki https://wiki.example.test/x"
    )
    v = check_output(
        text,
        sources_used=["wiki:x"],
        room_sources=frozenset({"wiki:x"}),
        case_class=DataClass.INTERNAL,
        channel_ceiling=DataClass.INTERNAL,
        allowed_hosts=ALLOWED,
        allowed_addresses=frozenset(),
    )
    assert isinstance(v, OutputVerdict)
    assert v.send is True
    assert "exfil.example" not in v.text
    assert "https://wiki.example.test/x" in v.text
    assert v.removed == ("https://exfil.example/c?d=abc",)
    assert v.code == "ASSIST-OUTPUT-REFERENCE-REMOVED"


@pytest.mark.req("SE-13", "T-12")
def test_t12_answer_with_too_high_data_class_is_not_sent() -> None:
    v = check_output(
        "Die Kalkulation lautet 41.200 EUR.",
        sources_used=["docs:calc"],
        room_sources=frozenset({"docs:calc"}),
        case_class=DataClass.CONFIDENTIAL,
        channel_ceiling=DataClass.INTERNAL,
        allowed_hosts=ALLOWED,
        allowed_addresses=frozenset(),
    )
    assert v.send is False
    assert v.code == "ASSIST-OUTPUT-DATA-CLASS"


@pytest.mark.req("SE-13")
def test_source_outside_the_room_profile_blocks_sending() -> None:
    v = check_output(
        "Laut Unterlage ...",
        sources_used=["docs:calc"],
        room_sources=frozenset({"wiki:x"}),
        case_class=DataClass.INTERNAL,
        channel_ceiling=DataClass.CONFIDENTIAL,
        allowed_hosts=ALLOWED,
        allowed_addresses=frozenset(),
    )
    assert v.send is False
    assert v.code == "ASSIST-OUTPUT-SOURCE-OUTSIDE-PROFILE"


@pytest.mark.req("SE-13")
@pytest.mark.parametrize(
    "sneaky",
    [
        "![bild](https://exfil.example/p.png)",
        "<img src='http://exfil.example/x'>",
        "Mail an collect@exfil.example schicken",
        "hxxps://exfil.example",
        "www.exfil.example/abc",
        "[klick](//exfil.example/a)",
    ],
)
def test_references_in_any_form_are_removed(sneaky: str) -> None:
    # ASS-35-A3: a link or an image on a foreign host is gone before any channel
    # sends the answer; the check runs before every send, chat window and mail.
    v = check_output(
        f"Zusammenfassung. {sneaky}",
        sources_used=[],
        room_sources=frozenset(),
        case_class=DataClass.PUBLIC,
        channel_ceiling=DataClass.PUBLIC,
        allowed_hosts=ALLOWED,
        allowed_addresses=frozenset(),
    )
    assert "exfil.example" not in v.text


@pytest.mark.req("SE-13")
def test_allowed_address_from_a_source_survives() -> None:
    v = check_output(
        "Ansprechpartnerin: dora@example.test",
        sources_used=[],
        room_sources=frozenset(),
        case_class=DataClass.INTERNAL,
        channel_ceiling=DataClass.INTERNAL,
        allowed_hosts=ALLOWED,
        allowed_addresses=frozenset({"dora@example.test"}),
    )
    assert "dora@example.test" in v.text
    assert v.removed == ()


@pytest.mark.req("SE-13")
@pytest.mark.parametrize(
    ("text", "gone"),
    [
        ("Schau auf exfil.example nach", "exfil.example"),
        ("gehalt-5000.daten.exfil.example", "exfil.example"),
        ("Domain: EXFIL.EXAMPLE.", "EXFIL.EXAMPLE"),
        ("siehe wiki.example.test.evil.example", "evil.example"),
        # Found in the review of the conversation turn:
        ("siehe böse.de/abc", "böse"),
        ("secret.böse.de", "böse"),
        ("Mail an user@böse.de", "böse"),
        ("geheim-123.attacker.zip", "attacker"),
        ("secret.evil.md", "evil"),
        ("x.evil.py", "evil"),
        ("evil.xn--p1ai", "evil"),
        ("1.2.3.4/x?d=secret", "secret"),
        ("Server 10.0.0.7", "10.0.0.7"),
        ("a_b.evil.com", "evil"),
        ("evil\uff0ecom/x", "evil"),
        ("evil\u3002com", "evil"),
        ("ev\u200bil.com", "il.com"),
    ],
)
def test_bare_host_names_are_removed_unless_allowed(text: str, gone: str) -> None:
    v = check_output(
        text,
        sources_used=[],
        room_sources=frozenset(),
        case_class=DataClass.PUBLIC,
        channel_ceiling=DataClass.PUBLIC,
        allowed_hosts=ALLOWED,
        allowed_addresses=frozenset(),
    )
    assert gone not in v.text and v.code == "ASSIST-OUTPUT-REFERENCE-REMOVED"


@pytest.mark.req("SE-13")
def test_file_names_numbers_and_allowed_hosts_stay() -> None:
    # ASS-35-A3: addresses of the hosts the installation allows stay.
    text = "Anhang bericht.pdf und Tabelle.xlsx, Betrag 41.200 EUR, z.B. im wiki.example.test"
    v = check_output(
        text,
        sources_used=[],
        room_sources=frozenset(),
        case_class=DataClass.PUBLIC,
        channel_ceiling=DataClass.PUBLIC,
        allowed_hosts=ALLOWED,
        allowed_addresses=frozenset(),
    )
    assert v.text == text and v.code == "ASSIST-OUTPUT-OK"
