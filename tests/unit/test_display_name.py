"""Display name "Assistant" in German and English (E-14, Ä-51; PLT-27, ASS-44).

The glossary of the kit lists "Assistant" as entry Nr. 45 and the old German
display word as replaced. Every German text a person can see — catalog,
pages, the module offer and the personal area of the manifest, the titles of
the data summary and the subject of a draft — is checked with the word check
of the kit; technical identifiers (`papaia-assist`, `assist-api`, roles) are
not texts and stay as they are. The tests carry NF-11 (German and English),
the requirement of this register the platform items PLT-27 and ASS-44 refine.
"""

from __future__ import annotations

import imaplib
from collections.abc import Iterator
from pathlib import Path
from typing import Any, cast

import httpx
import pytest
import yaml
from papaia_kit.ui.glossary import load_glossary
from papaia_kit.ui.words import find_replaced, html_segments
from standins.graph import GraphState

from app.connectors.drafts import DRAFT_SUBJECT
from app.connectors.graph import GraphMailbox
from app.connectors.imap_mailbox import DRAFTS, ImapMailbox
from app.core.own_area import Step
from app.core.personal_settings import CATEGORY_TITLES
from app.i18n.catalog import entries, translate

ROOT = Path(__file__).resolve().parents[2]
TEMPLATES = sorted((ROOT / "src" / "app" / "templates").rglob("*.html"))
MANIFEST = ROOT / "deploy" / "papaia-addon" / "papaia-app.yaml"
ENTRY = "assistenz"
# Lines of an IMAP answer; an alias, because the fake below has a method `list`.
Lines = list[bytes]


def _hits(text: str, kind: str = "text") -> list[str]:
    return [h.match for h in find_replaced(text, kind, ("de",)) if h.entry == ENTRY]


def _german_of(node: Any) -> Iterator[str]:
    """Every German text of a manifest part: the value of each `de` key."""
    if isinstance(node, dict):
        for key, value in node.items():
            if key == "de" and isinstance(value, str):
                yield value
            else:
                yield from _german_of(value)
    elif isinstance(node, list):
        for item in node:
            yield from _german_of(item)


def _manifest() -> dict[str, Any]:
    data = yaml.safe_load(MANIFEST.read_text(encoding="utf-8"))
    assert isinstance(data, dict)
    return data


@pytest.mark.req("NF-11")
def test_glossary_entry_45_names_the_module_assistant_and_replaces_the_old_word() -> None:
    entry = load_glossary().by_id[ENTRY]
    assert entry.nr == 45
    assert (entry.de.term, entry.de.plural) == ("Assistant", "Assistants")
    assert entry.en.term == "Assistant"
    assert _hits("Ihre Assistenz") == ["Assistenz"]


@pytest.mark.req("NF-11")
def test_no_german_catalog_text_uses_a_replaced_word() -> None:
    found = {key: _hits(text) for key, text in entries("de").items()}
    assert {key: hits for key, hits in found.items() if hits} == {}


@pytest.mark.req("NF-11")
def test_no_page_text_uses_a_replaced_word() -> None:
    found = []
    for page in TEMPLATES:
        segments, _ = html_segments(page.read_text(encoding="utf-8"))
        found += [(page.name, s.line, _hits(s.text, s.kind)) for s in segments]
    assert [f for f in found if f[2]] == []


@pytest.mark.req("NF-11")
def test_no_german_text_of_the_manifest_uses_a_replaced_word() -> None:
    manifest = _manifest()
    parts = {"exposes": manifest["exposes"], "personal_settings": manifest["personal_settings"]}
    found = [(name, t) for name, part in parts.items() for t in _german_of(part) if _hits(t)]
    assert found == []


@pytest.mark.req("NF-11")
def test_the_module_title_is_assistant_in_both_languages() -> None:
    assert translate("Assistant", "de") == "Assistant"
    assert translate("Assistant", "en") == "Assistant"
    manifest = _manifest()
    workspace = next(e for e in manifest["exposes"] if e["id"] == "assist.workspace")
    assert workspace["title"] == {"de": "Assistant", "en": "Assistant"}
    assert workspace["ui"][0]["title"] == {"de": "Assistant", "en": "Assistant"}
    assert manifest["personal_settings"]["title"] == {"de": "Assistant", "en": "Assistant"}


@pytest.mark.req("NF-11")
def test_the_titles_of_the_personal_area_use_the_display_name() -> None:
    assert CATEGORY_TITLES["memory_entries"] == {
        "de": "Gedächtnis von Assistant",
        "en": "Memory of the assistant",
    }
    assert CATEGORY_TITLES["inbox"]["de"] == "Eingang von Assistant"
    assert CATEGORY_TITLES["mandates"]["de"] == "Aufträge an Assistant"
    found = {key: _hits(t["de"]) for key, t in CATEGORY_TITLES.items()}
    assert {key: hits for key, hits in found.items() if hits} == {}


@pytest.mark.req("NF-11")
def test_the_disclosure_still_marks_an_automated_assistant() -> None:
    de = entries("de")
    assert de["I am {name}, an AI assistant."] == "Ich bin {name}, ein KI-Assistant."
    assert (
        de["This message was written by {name}, an AI assistant."]
        == "Diese Nachricht hat {name} geschrieben, ein KI-Assistant."
    )
    marked = de["The assistant must be marked as AI assistant; this cannot be switched off."]
    assert marked.startswith("Ein Assistant muss als KI-Assistant gekennzeichnet sein")
    assert "nicht abschalten" in marked


def test_the_draft_subject_names_assistant() -> None:
    assert DRAFT_SUBJECT == "Entwurf von Assistant / Draft by the assistant"
    assert _hits(DRAFT_SUBJECT) == []


def test_a_graph_draft_carries_the_subject() -> None:
    s = GraphState()
    s.add_message("m0")
    client = httpx.Client(
        transport=httpx.MockTransport(s.handler),
        base_url="https://graph.stand-in.example/v1.0",
        headers={"Authorization": f"Bearer {s.token}"},
    )
    GraphMailbox(client)(Step("draft", "m0", value="d-1"))
    drafts = [m for m in s.messages.values() if m.get("isDraft")]
    assert [m["subject"] for m in drafts] == [DRAFT_SUBJECT]


class _Imap:
    """Records what the mailbox appends; answers LIST with an existing drafts folder."""

    capabilities = ("IMAP4REV1", "MOVE")

    def __init__(self) -> None:
        self.appended: Lines = []
        self.closed = False

    def logout(self) -> tuple[str, Lines]:
        self.closed = True
        return "BYE", [b"done"]

    def list(self) -> tuple[str, Lines]:
        return "OK", [f'(\\HasNoChildren \\Drafts) "/" "{DRAFTS}"'.encode()]

    def append(self, folder: str, flags: str, when: str, message: bytes) -> tuple[str, Lines]:
        assert folder == DRAFTS
        self.appended.append(message)
        return "OK", [b"done"]


def test_an_imap_draft_carries_the_subject() -> None:
    conn = _Imap()
    box = ImapMailbox(lambda: cast(imaplib.IMAP4, conn))
    box(Step("draft", "<m0@example.org>", value="d-1"))
    assert conn.closed and len(conn.appended) == 1
    assert f"Subject: {DRAFT_SUBJECT}".encode() in conn.appended[0]
