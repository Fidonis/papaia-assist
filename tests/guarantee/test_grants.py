"""Standing grants outside Keycloak (SE-03, SE-04, NF-07, DS-03; T-02, T-03)."""

from __future__ import annotations

import pytest

from app.auth.grants import GrantRegistry, RunningStep, check_entra_app
from app.auth.sealed import SealedStore
from app.core.governance import Chain

SECRET = b"imap-password-of-anna"


def registry() -> GrantRegistry:
    return GrantRegistry(SealedStore.with_new_master_key(), Chain())


@pytest.mark.req("SE-03")
def test_grant_only_in_a_signed_in_session_of_the_person() -> None:
    r = registry()
    with pytest.raises(PermissionError):
        r.grant("anna", "imap", SECRET, session_of="ben")
    with pytest.raises(PermissionError):
        r.grant("anna", "imap", SECRET, session_of=None)
    g = r.grant("anna", "imap", SECRET, session_of="anna")
    assert r.chain.entries[-1].kind == "grant.created"
    assert r.chain.entries[-1].facts == {"target": "imap", "grant": g}


@pytest.mark.req("SE-03")
def test_use_is_journalled_once_per_day() -> None:
    r = registry()
    g = r.grant("anna", "imap", SECRET, session_of="anna")
    for _ in range(3):
        assert r.use(g, person="anna", target="imap", day="2026-11-17") == SECRET
    r.use(g, person="anna", target="imap", day="2026-11-18")
    assert [e.kind for e in r.chain.entries].count("grant.used") == 2


@pytest.mark.req("SE-03", "NF-07")
def test_after_revoke_no_new_credential_and_running_steps_end() -> None:
    r = registry()
    g = r.grant("anna", "imap", SECRET, session_of="anna")
    step = RunningStep(r, g, person="anna", target="imap")
    assert step.credential("2026-11-17") == SECRET
    r.revoke(g, by="anna")
    with pytest.raises(PermissionError) as err:
        r.use(g, person="anna", target="imap", day="2026-11-17")
    assert getattr(err.value, "code", "") == "ASSIST-GRANT-MISSING"
    with pytest.raises(PermissionError):
        step.credential("2026-11-17")
    assert step.status == "ASSIST-GRANT-MISSING"
    assert r.chain.entries[-1].kind == "grant.revoked"


@pytest.mark.req("SE-03")
def test_only_the_person_revokes_and_lists_own_grants() -> None:
    r = registry()
    g = r.grant("anna", "imap", SECRET, session_of="anna")
    r.grant("ben", "imap", b"x", session_of="ben")
    assert [x.target for x in r.grants_of("anna")] == ["imap"]
    with pytest.raises(PermissionError):
        r.revoke(g, by="ben")


@pytest.mark.req("SE-04")
def test_credential_does_not_open_for_another_person_or_target() -> None:
    r = registry()
    g = r.grant("anna", "imap", SECRET, session_of="anna")
    with pytest.raises(PermissionError):
        r.use(g, person="ben", target="imap", day="2026-11-17")
    with pytest.raises(PermissionError):
        r.use(g, person="anna", target="caldav", day="2026-11-17")


@pytest.mark.req("DS-03")
def test_switching_off_revokes_every_grant_at_once() -> None:
    r = registry()
    gs = [r.grant("anna", t, SECRET, session_of="anna") for t in ("imap", "caldav")]
    r.switch_off("anna", by="anna")
    for g in gs:
        with pytest.raises(PermissionError):
            r.use(g, person="anna", target="imap", day="d")
    assert r.grants_of("anna") == []


@pytest.mark.req("SE-04")
@pytest.mark.parametrize(
    ("access", "ok"),
    [
        (
            [
                {"id": "Mail.ReadWrite", "type": "Scope"},
                {"id": "Calendars.ReadWrite", "type": "Scope"},
            ],
            True,
        ),
        ([{"id": "Mail.Read", "type": "Role"}], False),
        ([{"id": "Calendars.ReadWrite", "type": "Role"}], False),
        ([{"id": "Mail.Send", "type": "Role"}], False),
        ([{"id": "User.Read", "type": "Scope"}], True),
    ],
)
def test_doctor_reports_application_rights_on_mail_or_calendar(
    access: list[dict[str, str]], ok: bool
) -> None:
    manifest = {
        "requiredResourceAccess": [
            {"resourceAppId": "00000003-0000-0000-c000-000000000000", "resourceAccess": access}
        ]
    }
    assert (check_entra_app(manifest) == []) is ok
