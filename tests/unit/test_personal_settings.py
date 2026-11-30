"""Groups of the personal settings area, fresh sign-in and the area's address (FA-77, SE-56)."""

from __future__ import annotations

import re
import time
from pathlib import Path

import pytest
from standins.realm import ISSUER, StandInRealm

from app.api.state import SETTING_VALUES, Installation
from app.auth.audit import AuditLog
from app.auth.realm import EndedSessions, RealmVerifier, allowlist_with_own_client, realm_chain
from app.core import personal_settings as ps
from app.core.levels import ACTION_TYPES, EffectClass

FIELD = re.compile(r"^[a-z][a-z0-9_]{0,63}$")


@pytest.mark.req("FA-77")
def test_every_personal_setting_is_in_exactly_one_group_under_a_plain_key() -> None:
    keys = [k for g in ps.GROUPS.values() for k in g.keys]
    assert len(keys) == len(set(keys))
    assert all(FIELD.fullmatch(k) for k in keys)
    assert all(FIELD.fullmatch(g) for g in ps.GROUPS)
    settable = {
        n
        for n, a in ACTION_TYPES.items()
        if a.effect not in (EffectClass.READ, EffectClass.FORBIDDEN)
    }
    assert {ps.LEVEL_KEYS[k] for k in keys if k in ps.LEVEL_KEYS} == settable
    assert {k for k in keys if k not in ps.LEVEL_KEYS} == set(SETTING_VALUES)
    sensitive = {g for g, d in ps.GROUPS.items() if d.sensitive}
    assert sensitive == {"approvals", "memory", "sharing"}


@pytest.mark.req("FA-77")
def test_the_version_of_a_group_follows_its_values_only() -> None:
    a = ps.etag("memory", {"learning_mode": "ask"})
    assert a == ps.etag("memory", {"learning_mode": "ask"})
    assert a != ps.etag("memory", {"learning_mode": "off"})
    assert a != ps.etag("sharing", {"learning_mode": "ask"})


@pytest.mark.req("FA-77", "SE-21")
def test_widening_is_any_step_towards_more_effect() -> None:
    assert ps.widens({"mail_mark": 0}, {"mail_mark": 1})
    assert not ps.widens({"mail_mark": 2}, {"mail_mark": 0})
    assert ps.widens({"approval_path": "page"}, {"approval_path": "chat"})
    assert ps.widens({"learning_mode": "off"}, {"learning_mode": "ask"})
    assert ps.widens({"disclose_to_assistants": "none"}, {"disclose_to_assistants": "free_busy"})
    assert not ps.widens({"disclose_to_assistants": "details"}, {"disclose_to_assistants": "none"})


@pytest.mark.req("FA-77", "SE-56")
def test_a_sign_in_counts_as_fresh_for_five_minutes() -> None:
    now = 1_000_000
    assert ps.fresh(now - 10, now=now)
    assert ps.fresh(now - 300, now=now)
    assert not ps.fresh(now - 301, now=now)
    assert not ps.fresh(None, now=now)
    assert not ps.fresh(now + 3600, now=now)


@pytest.mark.req("FA-77")
def test_the_address_of_the_area_is_a_plain_web_address_or_none() -> None:
    assert ps.area_url("") == ""
    assert ps.area_url(" https://me.example.org/ ") == "https://me.example.org/"
    assert ps.area_url("https://portal.example.org/me") == "https://portal.example.org/me"
    for bad in ("javascript:alert(1)", "me.example.org", "https://u:p@me.example.org", "ftp://x"):
        with pytest.raises(ValueError):
            ps.area_url(bad)


@pytest.mark.req("SE-56", "FA-77")
def test_the_verifier_hands_on_the_time_of_the_sign_in() -> None:
    realm = StandInRealm()
    chain = realm_chain(
        ISSUER,
        realm.keys(),
        allowlist=allowlist_with_own_client(None),
        revocations=lambda: None,
        audit=AuditLog(emit=lambda row: None),
    )
    verifier = RealmVerifier(chain, ended=EndedSessions())
    now = int(time.time())
    caller = verifier.verify(realm.token("anna", iat=now, auth_time=now - 5))
    assert caller.subject == "anna" and caller.auth_time == now - 5
    assert verifier.verify(realm.token("anna", auth_time=None)).auth_time is None


SRC = Path(__file__).resolve().parents[2] / "src" / "app"


def _calls(name: str) -> set[str]:
    return {
        str(f.relative_to(SRC))
        for f in SRC.rglob("*.py")
        if re.search(rf"\.{name}\(", f.read_text(encoding="utf-8"))
    }


@pytest.mark.req("FA-77", "SE-21", "DS-07")
def test_settings_are_written_only_by_the_api_on_the_ways_that_check_the_rules() -> None:
    # assist-core, the channels and the chat only read settings; the
    # database lets nobody but assist-api write them.
    assert _calls("save_settings") == {"api/state.py"}
    assert _calls("store_settings") == {"api/app.py", "api/me_v2.py", "routers/ui_settings.py"}
    grants = [
        line
        for f in sorted((SRC / "db" / "migrations").glob("*.sql"))
        for line in f.read_text(encoding="utf-8").splitlines()
        if "person_settings" in line and line.startswith("GRANT")
    ]
    writers = [g for g in grants if "INSERT" in g or "UPDATE" in g]
    assert writers == ["GRANT SELECT, INSERT, UPDATE ON assist.person_settings TO assist_api;"]


MIGRATIONS = SRC / "db" / "migrations"


@pytest.mark.req("DS-08")
def test_every_table_of_the_export_has_a_title_and_an_unknown_one_a_generic_title() -> None:
    tables = set(
        re.findall(
            r"CREATE TABLE (?:IF NOT EXISTS )?assist\.([a-z_]+)",
            "".join(f.read_text(encoding="utf-8") for f in MIGRATIONS.glob("*.sql")),
        )
    )
    assert tables <= set(ps.CATEGORY_TITLES)
    categories = ps.summary_categories({"zeta_table": [{}], "memory_entries": []})
    assert [c["id"] for c in categories] == ["memory_entries", "zeta_table"]
    unknown = categories[1]
    assert unknown["count"] == 1
    assert unknown["title"] == ps.OTHER_TITLE
    for category in categories:
        assert set(category["title"]) == {"de", "en"}
        assert "_" not in category["title"]["de"] + category["title"]["en"]


@pytest.mark.req("FA-77", "DS-07")
def test_runtime_options_are_objects_and_keep_their_type() -> None:
    s = Installation()
    runtime = ps.runtime("channels", s.ceilings, s.limits, "addressed_only")
    assert runtime["options"]["attentive_mode"] == [{"value": False}]
    assert ps.option_values(runtime)["attentive_mode"] == [False]
    approvals = ps.runtime("approvals", s.ceilings, s.limits, "addressed_only")["options"]
    assert all(type(o["value"]) is int for opts in approvals.values() for o in opts)
