"""Purpose and retention of every data category in the personal area (ME-09, PLT-57).

The summary of the module API (contract version 2) names, per category, why
the data is kept and how long. The periods come from the retention settings
the installation runs with (`ASSIST_MEMORY_MAX_DAYS`,
`ASSIST_REMINDERS_KEEP_DAYS`), so the area never states a period nothing keeps.
For the time after the account it names the operator, not a period.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
import yaml

from app.api.app import create_app
from app.api.auth import Caller
from app.api.state import Installation
from app.core.memory_store import MemoryStore
from app.core.retention import CHAT_LINES_KEPT, LeaverPolicy, MemoryPolicy

from .asgi import Client
from .signed_in import Aged, AgedVerifier

ROOT = Path(__file__).resolve().parents[2]
COMPOSE = ROOT / "deploy" / "papaia-addon" / "docker-compose.yml"
SUMMARY = "/api/v2/me/data/summary"
PERSON = "anna"
TOKENS: dict[str, Caller | Aged] = {"t-anna": Aged(Caller(PERSON, frozenset({"assist-member"})))}
CATEGORIES = ("memory", "reminders", "conversations", "settings", "journal")
# The personal area shows at most this many characters of an explanation.
HINT_MAX = 300


async def _export(person: str) -> dict[str, Any]:
    return {"person": person, "tables": {"memory_entries": [{"owner": person}]}}


def _summary(**kw: Any) -> list[dict[str, Any]]:
    state = Installation(exporter=_export, **kw)
    c = Client(create_app(state, AgedVerifier(TOKENS)))
    r = c.get(SUMMARY, headers={"Authorization": "Bearer t-anna"})
    assert r.status_code == 200, r.text
    categories: list[dict[str, Any]] = r.json()["categories"]
    return categories


def _by_id(categories: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    return {c["id"]: c for c in categories}


@pytest.mark.req("DS-08", "DS-05")
def test_every_category_of_the_summary_carries_purpose_and_retention() -> None:
    """ME-09-A1: each category with a purpose and a retention in German and English."""
    categories = _summary()
    assert [c["id"] for c in categories] == list(CATEGORIES)
    for c in categories:
        for key in ("purpose", "retention"):
            text = c[key]
            assert set(text) == {"de", "en"}, (c["id"], key)
            for lang, value in text.items():
                assert isinstance(value, str), (c["id"], key, lang)
                assert value.strip() == value and value, (c["id"], key, lang)
                assert len(value) <= HINT_MAX, (c["id"], key, lang)
        # A period is stated, never a promise without a number ("nach Frist").
        assert "Frist" not in c["retention"]["de"], c["id"]
        assert "period" not in c["retention"]["en"], c["id"]


@pytest.mark.req("DS-08", "DS-05")
def test_the_retention_states_the_periods_the_installation_keeps() -> None:
    """The periods are those of the retention settings, not fixed texts."""
    rows = _by_id(
        _summary(
            memory=MemoryStore(policy=MemoryPolicy(max_days=90)),
            reminders_keep_days=7,
        )
    )
    assert "90 Tage" in rows["memory"]["retention"]["de"]
    assert "90 days" in rows["memory"]["retention"]["en"]
    assert "7 Tage" in rows["reminders"]["retention"]["de"]
    assert "7 days" in rows["reminders"]["retention"]["en"]
    assert f"{CHAT_LINES_KEPT} Nachrichten" in rows["conversations"]["retention"]["de"]
    assert f"{CHAT_LINES_KEPT} messages" in rows["conversations"]["retention"]["en"]
    defaults = _by_id(_summary())
    assert "1095 Tage" in defaults["memory"]["retention"]["de"]


@pytest.mark.req("DS-05")
@pytest.mark.parametrize("days", [0, 30])
def test_no_period_is_promised_for_the_time_after_the_account(days: int) -> None:
    """No run erases a leaver by itself (ADR 0042), so the text names the operator."""
    for c in _summary(leaver_policy=LeaverPolicy(delete_after_days=days)):
        text = c["retention"]
        assert "bis der Betreiber sie löscht" in text["de"], c["id"]
        assert "until the operator deletes it" in text["en"], c["id"]
        assert "Deaktivierung" not in text["de"] and "deactivated" not in text["en"], c["id"]
    settings = _by_id(_summary(leaver_policy=LeaverPolicy(delete_after_days=days)))["settings"]
    assert not any(ch.isdigit() for ch in settings["retention"]["de"])


@pytest.mark.req("DS-05", "OP-09")
def test_assist_api_reads_the_same_retention_settings_as_assist_core() -> None:
    """Both services check the retention settings the same way at their start."""
    from app.services.main import retention_settings  # noqa: PLC0415

    got = retention_settings({"ASSIST_MEMORY_MAX_DAYS": "60", "ASSIST_LEAVER_DELETE_DAYS": "5"})
    assert got["memory"].policy.max_days == 60  # noqa: PLR2004
    assert got["leaver_policy"].delete_after_days == 5  # noqa: PLR2004
    with pytest.raises(SystemExit):
        retention_settings({"ASSIST_MEMORY_MAX_DAYS": "1096"})
    services = yaml.safe_load(COMPOSE.read_text(encoding="utf-8"))["services"]
    for name in ("ASSIST_MEMORY_MAX_DAYS", "ASSIST_LEAVER_DELETE_DAYS"):
        assert (
            services["assist-api"]["environment"][name]
            == services["assist-core"]["environment"][name]
        ), name
