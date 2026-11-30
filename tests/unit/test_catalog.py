"""Error catalogue in German and English (AR-15)."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from app import states
from app.errors import CATALOG, gate_codes, message
from app.i18n.catalog import entries, languages
from app.routers import ui_settings as ui

SRC = Path(__file__).resolve().parents[2] / "src" / "app"


@pytest.mark.req("AR-15")
def test_every_code_in_the_source_is_in_the_catalogue() -> None:
    used: set[str] = set()
    for f in SRC.rglob("*.py"):
        used |= set(re.findall(r'"(ASSIST-[A-Z0-9-]*[A-Z0-9])"', f.read_text()))
    used |= set(gate_codes()) | {f"ASSIST-GATE-LEVEL-{n}" for n in range(1, 6)}
    # Messages of pattern 8 in the conversation have their own checked file (ADR 0045).
    assert used - set(CATALOG) - states.module_codes() == set()


@pytest.mark.req("AR-15")
def test_german_catalogue_translates_every_text() -> None:
    assert "de" in languages()
    de = entries("de")
    missing = [en for en in CATALOG.values() if not de.get(en)]
    assert missing == []


@pytest.mark.req("AR-15")
def test_message_in_both_languages() -> None:
    assert message("ASSIST-MODEL-BUDGET", "en").startswith("Today's model budget")
    assert message("ASSIST-MODEL-BUDGET", "de").startswith("Das heutige Modellbudget")


@pytest.mark.req("AR-15", "AR-18")
def test_every_page_text_is_translated() -> None:

    texts: set[str] = set()
    for f in (SRC / "templates").rglob("*.html"):
        texts |= set(re.findall(r'_\("((?:[^"\\]|\\.)*)"\)', f.read_text()))
    texts |= set(ui.ACTION_LABELS.values()) | set(ui.LEVEL_NAMES)
    texts |= {v for _, v in (*ui.PROFILES, *ui.LEARNING, *ui.GROUP)}
    de = entries("de")
    assert sorted(t for t in texts if not de.get(t)) == []
