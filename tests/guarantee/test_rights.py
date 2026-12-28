"""Rights collection: borrowed rights only (SE-01 to SE-06, AR-08, ADR 0006).

Pure checks run always. The live part against Keycloak is marked `live` and
runs with `make test-live` on the development stack.
"""

from __future__ import annotations

import time

import pytest
from dev_identity import KeycloakExchange

from app.auth.identity import ChannelAccount, LinkRegistry, sender_identity
from app.auth.sealed import SealedStore, SealError
from app.auth.step_token import StepTokenError, check_step_token
from app.core.assistants import AssistantError, AssistantSpec, validate_assistant

NOW = 1_800_000_000


def claims(**over: object) -> dict[str, object]:
    base: dict[str, object] = {
        "iss": "http://localhost:56080/realms/papaia",
        "sub": "user-anna",
        "aud": "mcp-wiki",
        "azp": "assist-gate",
        "iat": NOW,
        "exp": NOW + 300,
    }
    base.update(over)
    return base


def check(c: dict[str, object]) -> None:
    check_step_token(
        c,
        issuer="http://localhost:56080/realms/papaia",
        target="mcp-wiki",
        person="user-anna",
        gate_client="assist-gate",
        now=NOW,
    )


@pytest.mark.req("SE-02", "T-01")
def test_valid_step_token_passes() -> None:
    check(claims())


@pytest.mark.req("SE-02", "T-01")
@pytest.mark.parametrize(
    ("over", "code"),
    [
        ({"aud": ["mcp-wiki", "mcp-docs"]}, "ASSIST-TOKEN-AUDIENCE"),
        ({"aud": ["mcp-wiki"]}, None),
        ({"aud": "mcp-docs"}, "ASSIST-TOKEN-AUDIENCE"),
        ({"exp": NOW + 301}, "ASSIST-TOKEN-LIFETIME"),
        ({"iat": NOW - 10, "exp": NOW + 301}, "ASSIST-TOKEN-LIFETIME"),
        ({"exp": NOW - 1}, "ASSIST-TOKEN-EXPIRED"),
        ({"azp": "assist-web"}, "ASSIST-TOKEN-PARTY"),
        ({"sub": "user-ben"}, "ASSIST-TOKEN-SUBJECT"),
        ({"iss": "http://evil.example/realms/papaia"}, "ASSIST-TOKEN-ISSUER"),
    ],
)
@pytest.mark.sector("E-05")
def test_step_token_deviations_are_rejected(over: dict[str, object], code: str | None) -> None:
    if code is None:
        check(claims(**over))
        return
    with pytest.raises(StepTokenError) as err:
        check(claims(**over))
    assert err.value.code == code


@pytest.mark.req("SE-01")
def test_assistant_without_responsible_person_is_rejected() -> None:
    with pytest.raises(AssistantError, match="responsible"):
        validate_assistant(AssistantSpec(name="Mira", principal="person:anna", responsible=""))


@pytest.mark.req("SE-01")
def test_shared_principal_is_rejected() -> None:
    with pytest.raises(AssistantError, match="principal"):
        validate_assistant(
            AssistantSpec(name="Mira", principal="person:anna,person:ben", responsible="anna")
        )


@pytest.mark.req("SE-04", "T-03")
def test_t03_sealed_credential_not_readable_from_a_dump() -> None:
    store = SealedStore.with_new_master_key()
    row = store.seal(grant_id="g1", person="anna", target="imap", secret=b"pa55-imap")
    assert b"pa55-imap" not in row.ciphertext
    assert b"pa55-imap" not in row.wrapped_key
    assert store.open(row, grant_id="g1", person="anna", target="imap") == b"pa55-imap"


@pytest.mark.req("SE-04", "T-03")
@pytest.mark.parametrize(
    "ctx",
    [
        {"grant_id": "g2", "person": "anna", "target": "imap"},
        {"grant_id": "g1", "person": "ben", "target": "imap"},
        {"grant_id": "g1", "person": "anna", "target": "graph"},
    ],
)
def test_t03_sealed_credential_bound_to_its_context(ctx: dict[str, str]) -> None:
    store = SealedStore.with_new_master_key()
    row = store.seal(grant_id="g1", person="anna", target="imap", secret=b"x")
    with pytest.raises(SealError):
        store.open(row, **ctx)


@pytest.mark.req("SE-04", "T-03")
def test_t03_other_master_key_cannot_open() -> None:
    row = SealedStore.with_new_master_key().seal(
        grant_id="g1", person="anna", target="imap", secret=b"x"
    )
    with pytest.raises(SealError):
        SealedStore.with_new_master_key().open(row, grant_id="g1", person="anna", target="imap")


@pytest.mark.req("SE-06", "T-05")
def test_t05_unlinked_sender_is_external() -> None:
    reg = LinkRegistry()
    ident = sender_identity(reg, ChannelAccount(channel="zulip", account="u-17"))
    assert ident.external is True
    assert ident.person is None


@pytest.mark.req("SE-06", "T-05")
def test_t05_linked_sender_is_a_person_and_the_link_is_journalled() -> None:
    reg = LinkRegistry()
    event = reg.link(ChannelAccount("zulip", "u-17"), person="anna", confirmed_in_session=True)
    assert event.kind == "link.created"
    ident = sender_identity(reg, ChannelAccount("zulip", "u-17"))
    assert (ident.external, ident.person) == (False, "anna")


@pytest.mark.req("SE-06")
def test_link_without_signed_in_confirmation_is_rejected() -> None:
    reg = LinkRegistry()
    with pytest.raises(PermissionError):
        reg.link(ChannelAccount("zulip", "u-17"), person="anna", confirmed_in_session=False)


@pytest.mark.req("SE-06")
def test_display_name_never_links() -> None:
    reg = LinkRegistry()
    reg.link(ChannelAccount("zulip", "u-17"), person="anna", confirmed_in_session=True)
    ident = sender_identity(reg, ChannelAccount("zulip", "u-99", display_name="Anna Adler"))
    assert ident.external is True


@pytest.mark.live
@pytest.mark.req("SE-02", "SE-03", "T-01", "T-02")
@pytest.mark.stack
def test_live_exchange_yields_single_audience_tokens() -> None:  # pragma: no cover - live
    with KeycloakExchange.from_dev_values() as ex:
        grant = ex.grant_for_dev_user("anna")
        for target in ("mcp-wiki", "mcp-docs", "mcp-knowledge-map"):
            tok = ex.step_token(grant, target)
            assert tok.audience == target
            assert tok.expires_at - time.time() <= 300
