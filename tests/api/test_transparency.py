"""Transparency page: standing grants, their use per day and revocation (SE-03, T-02)."""

from __future__ import annotations

import re

import pytest

from app.auth.grants import RunningStep

from .test_pages import page_client, signed_in


@pytest.mark.req("SE-03")
def test_page_lists_own_grants_with_use_per_day() -> None:
    c, s = page_client()
    gid = s.grants.grant("anna", "mail", b"x", session_of="anna")
    s.grants.grant("ben", "calendar", b"y", session_of="ben")
    s.grants.use(gid, person="anna", target="mail", day="2026-11-16")
    r = c.get("/transparency", headers=signed_in(**{"Accept-Language": "de"}))
    assert r.status_code == 200
    assert "Vollmachten" in r.text and gid in r.text and "2026-11-16" in r.text
    assert "calendar" not in r.text


@pytest.mark.req("SE-03")
def test_revocation_on_the_page_ends_running_steps() -> None:
    c, s = page_client()
    gid = s.grants.grant("anna", "mail", b"x", session_of="anna")
    step = RunningStep(s.grants, gid, "anna", "mail")
    step.credential("2026-11-17")
    r = c.post("/transparency/revoke", headers=signed_in(), data={"csrf": "c1", "grant": gid})
    assert r.status_code == 303
    assert s.grants.grants_of("anna") == []
    with pytest.raises(PermissionError):
        step.credential("2026-11-17")
    assert step.status == "ASSIST-GRANT-MISSING"
    assert [e.kind for e in s.chain.entries][-1] == "grant.revoked"


@pytest.mark.req("SE-03", "SE-56")
def test_revocation_needs_csrf_and_only_touches_own_grants() -> None:
    c, s = page_client()
    other = s.grants.grant("ben", "mail", b"y", session_of="ben")
    own = s.grants.grant("anna", "mail", b"x", session_of="anna")
    r = c.post("/transparency/revoke", headers=signed_in(), data={"csrf": "bad", "grant": own})
    assert r.status_code == 403
    r = c.post("/transparency/revoke", headers=signed_in(), data={"csrf": "c1", "grant": other})
    assert r.status_code == 404
    assert len(s.grants.grants_of("ben")) == 1 and len(s.grants.grants_of("anna")) == 1


@pytest.mark.req("FA-76", "SE-34")
def test_page_shows_everything_and_matches_the_chain() -> None:
    from app.core.memory import MemoryEntry  # noqa: PLC0415
    from app.peers.exchange import Exchange  # noqa: PLC0415

    c, s = page_client()
    gid = s.grants.grant("anna", "mail", b"x", session_of="anna")
    s.reads.record("anna", "2026-11-17", "wiki:vertrieb")
    s.reads.record("ben", "2026-11-17", "wiki:personal")
    s.actions.record("anna", "mail.move", origin="person", undo="mail.move INBOX")
    s.memory.add(
        MemoryEntry(
            "anna",
            "Kaffee schwarz",
            "preference",
            "dm:anna",
            "m1",
            0,
            "persoenlich",
            True,
            None,
            False,
        )
    )
    x = Exchange(
        "x1",
        "c1",
        "availability.ask",
        "mira",
        "vera",
        "ben",
        "anna",
        {"from": "2026-11-24T08:00"},
        {"slots": []},
    )
    s.exchanges.record(x, "receiver")
    html = c.get("/transparency", headers=signed_in(**{"Accept-Language": "de"})).text
    for text in (
        gid,
        "wiki:vertrieb",
        "mail.move",
        "availability.ask",
        "Gelesene Quellen",
        "Austausch mit anderen Assistants",
    ):
        assert text in html
    assert "wiki:personal" not in html
    # Memory entries are listed in the personal area only (ASS-08-A6).
    assert "Kaffee schwarz" not in html
    shown_seq = set(re.findall(r'data-seq="(\d+)"', html))
    chain_seq = {
        str(e.seq) for e in s.chain.entries if e.kind == "action.done" and e.subject == "anna"
    }
    assert shown_seq == chain_seq
    days = {
        e.facts["day"] for e in s.chain.entries if e.kind == "source.read" and e.subject == "anna"
    }
    assert days == set(re.findall(r'data-day="([0-9-]+)"', html))
