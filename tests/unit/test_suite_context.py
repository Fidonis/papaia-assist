"""The signed context towards servers of the suite, and the app builder's channel (ADR 0036).

Checked against stand-ins of the identity provider and of the builder's
assistant channel (written from its published contract), not on a live system.
"""

from __future__ import annotations

import asyncio
import base64
import dataclasses
import hashlib
import json
import os
from typing import Any

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import ec
from fastapi import FastAPI
from standins.keycloak import GATE, ISSUER, StandInKeycloak
from standins.studio import AUDIENCE, DRAFTS, STOCK, URL, StandInStudio
from standins.studio import ISSUER as CONTEXT_ISSUER

from app.auth.assist_context import ContextError, ContextSigner, participants, token_hash
from app.auth.registry_grant import GateExchange, MemoryGrantStore, RegistryGrants
from app.auth.sealed import SealedStore
from app.core.content import DataClass
from app.core.platform_tools import (
    ALL,
    CatalogueError,
    RoomContext,
    Server,
    ToolError,
    pin_of,
    placeholder,
    room_of,
    suite_class,
)
from app.core.room_checks import Question
from app.services.gate_link import GateClient, add_gate_routes
from app.services.gate_tools import GateDrafts, MemoryToolStore, ToolLink

SERVER = Server(
    name="apps",
    title="Apps",
    url=URL,
    audience=AUDIENCE,
    scope=f"aud-{AUDIENCE}",
    data_class=DataClass.CONFIDENTIAL,
    context=True,
    group_answers=True,
    drafts_url=DRAFTS,
)


def secret() -> str:
    return "whsec_" + base64.b64encode(os.urandom(32)).decode()


CORE, API = secret(), secret()


def run(coro: Any) -> Any:
    return asyncio.run(coro)


def signer() -> ContextSigner:
    return ContextSigner(ec.generate_private_key(ec.SECP256R1()), CONTEXT_ISSUER)


# The claims of `bearer()` as the gate holds them, checked when it got the token.
CLAIMS = {"sub": "anna", "aud": AUDIENCE}


def bearer(**claims: Any) -> str:
    return jwt.encode({"sub": "anna", "aud": AUDIENCE, **claims}, "k" * 32, algorithm="HS256")


class Rig:
    def __init__(self, *tools: dict[str, Any]) -> None:
        self.kc = StandInKeycloak()
        self.kc.person_ids = {"anna": "p-anna"}
        self.signer = signer()
        self.studio = StandInStudio(self.signer.jwks)
        if tools:
            self.studio.tools = [dict(t) for t in tools]
        self.grants = RegistryGrants(
            MemoryGrantStore(),
            SealedStore.with_new_master_key(),
            GateExchange(self.kc.client(), ISSUER, *GATE),
        )
        self.store = MemoryToolStore()
        studio = self.studio.client()
        self.link = ToolLink(
            lambda: (SERVER,),
            self.grants,
            self.store,
            http=lambda server: studio,
            signer=self.signer,
        )
        app = FastAPI()
        add_gate_routes(app, self.grants, {"assist-core": CORE, "assist-api": API}, tools=self.link)
        self.app = app
        self.core, self.api = self.client("assist-core", CORE), self.client("assist-api", API)
        run(self.api.grant("anna", self.kc.code_for("anna"), "v", "http://a/cb"))
        run(self.api.tool_release("anna", "apps", "lager-bestand", scope=ALL, reads_only=True))

    def client(self, caller: str, key: str) -> GateClient:
        http = httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app), base_url="http://g")
        return GateClient(http, caller=caller, secret=key)

    def call(self, room: RoomContext | None = None) -> dict[str, Any]:
        pin = pin_of(STOCK, contract=True)
        return dict(
            run(
                self.core.tool_call(
                    "anna",
                    "apps",
                    "lager-bestand",
                    pin,
                    {"artikel": "Toner"},
                    assistant="vera",
                    room=room,
                    question=Question.new("web:room:" + "a" * 32),
                )
            )
        )


# -- the assertion itself -------------------------------------------------------


@pytest.mark.req("SE-02", "AR-08")
def test_the_context_names_assistant_person_room_and_binds_itself_to_the_token() -> None:
    s = signer()
    raw = bearer()
    signed = s.sign(
        audience=AUDIENCE, bearer=raw, claims=CLAIMS, assistant="vera", room=RoomContext("direct")
    )
    header = jwt.get_unverified_header(signed)
    assert (header["typ"], header["alg"], header["kid"]) == (
        "papaia-assist-context+jwt",
        "ES256",
        s.kid,
    )
    key = jwt.PyJWK(s.jwks()["keys"][0]).key
    claims = jwt.decode(signed, key, algorithms=["ES256"], audience=AUDIENCE)
    assert claims["iss"] == CONTEXT_ISSUER and claims["sub"] == "anna"
    assert claims["act"] == {"sub": "assist:vera"} and claims["ty_room"] == "direct"
    expected = base64.urlsafe_b64encode(hashlib.sha256(raw.encode()).digest()).rstrip(b"=")
    assert claims["ty_tok"] == token_hash(raw) == expected.decode()
    assert claims["exp"] - claims["iat"] == 60 and "ty_participants" not in claims
    # Every request gets its own assertion: the server accepts each id once.
    again = jwt.decode(
        s.sign(
            audience=AUDIENCE,
            bearer=raw,
            claims=CLAIMS,
            assistant="vera",
            room=RoomContext("direct"),
        ),
        key,
        algorithms=["ES256"],
        audience=AUDIENCE,
    )
    assert again["jti"] != claims["jti"]
    # The key set holds the public key only.
    assert "d" not in s.jwks()["keys"][0]


@pytest.mark.req("SE-02")
def test_an_assistant_id_or_key_that_does_not_fit_is_not_signed() -> None:
    with pytest.raises(ContextError):
        signer().sign(
            audience=AUDIENCE,
            bearer=bearer(),
            claims=CLAIMS,
            assistant="vera mit Leerzeichen",
            room=RoomContext("direct"),
        )
    with pytest.raises(ContextError):
        ContextSigner(ec.generate_private_key(ec.SECP384R1()), CONTEXT_ISSUER)


@pytest.mark.req("SE-10", "SE-11")
def test_the_member_list_holds_every_member_with_the_person_first_up_to_one_hundred() -> None:
    room = RoomContext("group", ("p-ben", "assist-unknown:x"), 3)
    assert participants(room, "p-anna") == {
        "count": 3,
        "person_ids": ["p-anna", "p-ben", "assist-unknown:x"],
    }
    # The person under another account in the room is counted once.
    assert participants(RoomContext("group", ("p-anna", "p-ben"), 3), "p-anna") == {
        "count": 2,
        "person_ids": ["p-anna", "p-ben"],
    }
    big = RoomContext("group", tuple(f"p-{i}" for i in range(100)), 101)
    assert participants(big, "p-anna") == {"count": 101}
    # Without the person's own id no list a server would accept: none at all.
    assert participants(room, None) is None
    assert participants(RoomContext("direct"), "p-anna") is None


@pytest.mark.req("SE-10")
def test_the_room_comes_from_the_channel_and_never_leaves_out_a_member() -> None:
    room = room_of(
        False,
        ("@anna", "@vera", "@ben", "@guest"),
        principal="@anna",
        own="@vera",
        persons={"@ben": "p-ben"},
    )
    assert room == RoomContext("group", ("p-ben", placeholder("@guest")), 3)
    assert placeholder("@guest") == placeholder("@guest") != placeholder("@other")
    direct = room_of(True, ("@anna", "@vera"), principal="@anna", own="@vera", persons={})
    assert direct == RoomContext("direct")
    for bad in (
        {"kind": "group", "others": ["p-ben"], "count": 1},  # fewer than listed
        {"kind": "direct", "others": ["p-ben"], "count": 2},
        {"kind": "group", "others": ["mit leerzeichen"], "count": 2},
        {"kind": "lobby"},
    ):
        with pytest.raises(ValueError, match="room"):
            RoomContext.from_json(bad)


@pytest.mark.req("AR-05", "AR-13")
def test_a_server_takes_context_group_answers_and_drafts_only_together() -> None:
    assert (SERVER.context, SERVER.group_answers, SERVER.drafts_url) == (True, True, DRAFTS)
    for changes in (
        {"context": False},
        {"drafts_url": "http://studio.test/drafts"},
    ):
        with pytest.raises(CatalogueError):
            dataclasses.replace(SERVER, **changes)
    assert suite_class("employee") is DataClass.CONFIDENTIAL
    assert suite_class("professional_secret") is DataClass.RESTRICTED
    assert suite_class("unknown") is DataClass.RESTRICTED


@pytest.mark.req("AR-05")
def test_with_context_a_tool_is_pinned_by_its_contract_not_by_its_wording() -> None:
    reworded = {**STOCK, "description": "Stock of an article. (app Lager)", "title": "Stock"}
    assert pin_of(reworded, contract=True) == pin_of(STOCK, contract=True)
    assert pin_of(reworded) != pin_of(STOCK)
    changed = {**STOCK, "_meta": {**STOCK["_meta"], "papaia/contract_digest": "sha256:b"}}
    assert pin_of(changed, contract=True) != pin_of(STOCK, contract=True)


# -- through the gate to the builder's channel -------------------------------------


@pytest.mark.req("SE-02", "AR-05")
def test_a_direct_question_carries_the_signed_context_on_every_request() -> None:
    r = Rig()
    offers = run(r.core.tool_offers("anna", "vera"))
    assert [(t["tool"], t["data_class"]) for t in offers] == [("lager-bestand", "internal")]
    out = r.call()
    assert "Toner" in out["text"] and out["data_class"] == "internal"
    assert out["room_safe"] is False
    # Initialize, the notification, the list and the call each with their own assertion.
    rooms = {c["ty_room"] for c in r.studio.contexts}
    assert rooms == {"direct"} and len(r.studio.seen_jti) == len(r.studio.contexts) >= 4
    assert {c["act"]["sub"] for c in r.studio.contexts} >= {"assist:vera"}


@pytest.mark.req("SE-10", "SE-12")
def test_a_small_group_room_gets_the_answer_all_members_may_see() -> None:
    r = Rig()
    r.studio.may_open = {"p-anna": True, "p-ben": True}
    out = r.call(RoomContext("group", ("p-ben",), 2))
    assert out["room_safe"] is True and out["abstracted"] is False and "Toner" in out["text"]
    listed = [c["ty_participants"] for c in r.studio.contexts if c["ty_room"] == "group"]
    assert listed[-1] == {"count": 2, "person_ids": ["p-anna", "p-ben"]}


@pytest.mark.req("SE-10", "SE-12")
def test_when_one_member_lacks_the_right_the_answer_is_abstracted_with_the_apps_link() -> None:
    r = Rig()
    r.studio.may_open = {"p-anna": True, "p-ben": True}
    out = r.call(RoomContext("group", ("p-ben", placeholder("@guest")), 3))
    assert out["room_safe"] is True and out["abstracted"] is True
    assert out["link"] == "https://studio.test/a/lager" and "Toner" not in out["text"]


@pytest.mark.req("SE-10")
def test_above_one_hundred_members_only_the_count_goes_and_only_public_content_comes() -> None:
    r = Rig()
    big = RoomContext("group", tuple(f"p-{i}" for i in range(120)), 121)
    with pytest.raises(ToolError) as caught:
        r.call(big)
    assert caught.value.code == "ASSIST-TOOLS-ROOM"
    assert r.studio.contexts[-1]["ty_participants"] == {"count": 121}


@pytest.mark.req("SE-10", "SE-12")
@pytest.mark.parametrize(
    ("refusal", "code"),
    [
        ("context_participants", "ASSIST-TOOLS-ROOM"),
        ("unavailable", "ASSIST-TOOLS-ROOM"),
        ("room_class", "ASSIST-TOOLS-ROOM"),
        ("rate_limited", "ASSIST-TOOLS-BUSY"),
        ("forbidden", "ASSIST-TOOLS-FAILED"),
    ],
)
def test_refusals_of_the_channel_become_neutral_codes(refusal: str, code: str) -> None:
    r = Rig()
    r.studio.refuse_tool = refusal
    with pytest.raises(ToolError) as caught:
        r.call(RoomContext("group", ("p-ben",), 2))
    assert caught.value.code == code


@pytest.mark.req("SE-14")
def test_a_tool_above_the_servers_class_is_not_offered() -> None:
    r = Rig({**STOCK, "_meta": {**STOCK["_meta"], "papaia/data_class": "special"}})
    assert run(r.core.tool_offers("anna", "vera")) == []


@pytest.mark.req("SE-02")
def test_the_gate_publishes_only_the_public_key_set() -> None:
    r = Rig()
    client = httpx.AsyncClient(transport=httpx.ASGITransport(app=r.app), base_url="http://g")
    got = run(client.get("/context/jwks.json"))
    assert got.status_code == 200 and got.json() == r.signer.jwks()
    assert all("d" not in k for k in got.json()["keys"])


# -- drafts ------------------------------------------------------------------------


@pytest.mark.req("SE-26", "AR-09")
def test_a_confirmed_draft_is_prepared_and_only_a_link_to_the_server_comes_back() -> None:
    r = Rig()
    drafts = GateDrafts(r.core, "anna", "apps", assistant="vera")
    out = run(drafts.prepare("Eine Liste für Urlaubsanträge im Team"))
    assert out["link"].startswith("https://studio.test/my-apps/new#")
    assert (out["name"], out["tier"], out["approver"]) == ("Urlaubsliste", "T", "Team")
    assert r.studio.contexts[-1]["ty_room"] == "direct"
    # A link to anywhere else is not passed on.
    r.studio.draft_body = {"link": "https://elsewhere.test/x"}
    with pytest.raises(ToolError) as caught:
        run(drafts.prepare("Eine Liste für Urlaubsanträge im Team"))
    assert caught.value.code == "ASSIST-TOOLS-PROTOCOL"
    r.studio.draft_body, r.studio.draft_status = {}, 403
    with pytest.raises(ToolError) as caught:
        run(drafts.prepare("Eine Liste für Urlaubsanträge im Team"))
    assert caught.value.code == "ASSIST-DRAFT-QUALIFICATION"


@pytest.mark.req("FA-73")
def test_a_stop_of_drafts_holds_in_the_gate() -> None:
    r = Rig()

    async def stopped(action: str) -> bool:
        return action == "app.draft"

    r.link.stopped = stopped
    with pytest.raises(ToolError) as caught:
        run(GateDrafts(r.core, "anna", "apps", assistant="vera").prepare("Eine Liste für alles"))
    assert caught.value.code == "ASSIST-GATE-STOPPED"


def test_a_server_with_context_needs_the_key() -> None:
    with pytest.raises(ContextError):
        ToolLink(
            lambda: (SERVER,),
            RegistryGrants(
                MemoryGrantStore(),
                SealedStore.with_new_master_key(),
                GateExchange(StandInKeycloak().client(), ISSUER, *GATE),
            ),
            MemoryToolStore(),
            http=lambda server: httpx.AsyncClient(),
        )
    assert json.dumps(signer().jwks())
