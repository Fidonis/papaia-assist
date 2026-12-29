"""Tool release, identity and write confirmation per person at assist-gate (ASS-28, ASS-29, ASS-30).

One test per acceptance criterion, named in its docstring. The rig is the
gate with the kit's catalog reader on a file, a stand-in identity provider and
stand-in tool servers that record every token they receive
(`standins.tool_rig`). Every test ends with `only_persons`: no token without
the subject of a person, for exactly one audience, ever reached a server.

Covered at the joint test, as they need the installed stack: ASS-28-A1 with
the add-on installer, ASS-29-A1 with the realm of the installer, ASS-29-A4
(realm set-up of Flow after the one of the assistant).
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from papaia_kit.audit import validate_event
from standins.catalog import entry, operation
from standins.keycloak import GATE, ISSUER
from standins.tool_rig import (
    DOCS,
    LIVE_SEARCH,
    NOTE_OP,
    SEARCH_OP,
    TAG,
    VECTORS,
    WIKI,
    Rig,
    archive,
    offered_tag,
    run,
    subjects,
)

from app.auth.registry_grant import GrantMissingError
from app.channels.web import MemoryWebChat
from app.core import occasions as occ
from app.core.occasions import OccasionCard
from app.core.platform_tools import ALL, PERSONS, PlatformTool, RoomContext, ToolError
from app.core.reminders import Job, MemoryReminders, Reminder
from app.core.room_checks import Question
from app.errors import CATALOG
from app.services.gate_occasions import GateSource

BERLIN = ZoneInfo("Europe/Berlin")
START = datetime(2026, 11, 20, 8, 0, tzinfo=UTC)
CHECK = timedelta(seconds=occ.CHECK_S)


def release(r: Rig, server: str, tool: str, scope: str = ALL) -> None:
    run(r.api.tool_release("ada", server, tool, scope=scope, reads_only=True))


def refused(r: Rig, person: str, server: str, tool: str, pin: str) -> str:
    with pytest.raises(ToolError) as no:
        run(r.core.tool_call(person, server, tool, pin, {"query": "D-a"}))
    return no.value.code


# -- ASS-28: tool servers from the catalog, released per organisation and person --


@pytest.mark.req("AR-05", "AR-13")
def test_ass_28_a1_a_new_catalog_entry_is_listed_with_the_catalogs_texts(tmp_path: Path) -> None:
    """ASS-28-A1: the server appears without a file of the assistant and without a restart."""
    r = Rig(tmp_path)
    link = r.link
    assert run(r.api.tool_list("ada")) == []
    r.catalog(DOCS)
    [docs] = run(r.api.tool_list("ada"))
    tools = {t["tool"]: t for t in docs["tools"]}
    assert (docs["server"], docs["title"]) == ("docs-archive", "Archiv")
    assert (tools["search_documents"]["title"], tools["search_documents"]["data_class"]) == (
        "Dokumente suchen",
        "confidential",
    )
    assert (tools["search_documents"]["effect"], tools["add_note"]["effect"]) == ("read", "write")
    # The same gate, nothing reloaded; the list is the catalog's, the server was not asked.
    assert r.link is link and r.docs.lists == 0 and r.claims == []


@pytest.mark.req("SE-21", "AR-05")
def test_ass_28_a2_before_a_release_no_call_reaches_the_server(tmp_path: Path) -> None:
    """ASS-28-A2: anna asks before the release: the server's access log stays empty."""
    r = Rig(tmp_path, DOCS)
    assert r.offers("anna") == []
    assert refused(r, "anna", "docs-archive", "search_documents", "sha256:x") == (
        "ASSIST-TOOLS-NOT-RELEASED"
    )
    assert r.docs.lists == 0 and r.docs.calls == [] and r.claims == []


@pytest.mark.req("SE-02", "SE-21")
def test_ass_28_a3_a_release_for_the_organisation_calls_with_annas_token(tmp_path: Path) -> None:
    """ASS-28-A3: after ada's release for the organisation the call carries anna's token."""
    r = Rig(tmp_path, DOCS)
    release(r, "docs-archive", "search_documents")
    r.ask("anna")
    assert subjects(r.docs) == ["anna"]
    assert {c["sub"] for c in r.claims} == {"anna"}
    r.only_persons()


@pytest.mark.req("FA-77", "SE-21")
def test_ass_28_a4_a_person_who_switched_off_is_never_called_for(tmp_path: Path) -> None:
    """ASS-28-A4: anna switches the server off; no call for anna, a call for ben."""
    r = Rig(tmp_path, DOCS)
    release(r, "docs-archive", "search_documents")
    [offer] = run(r.core.tool_offers("anna"))
    run(r.api.tool_switch("anna", "docs-archive", on=False))
    before = len(r.claims)
    assert r.offers("anna") == []
    # Not even a call the core makes on its own with a pin it still holds.
    code = refused(r, "anna", "docs-archive", "search_documents", offer["pin"])
    assert code == "ASSIST-TOOLS-NOT-RELEASED"
    r.ask("ben")
    assert subjects(r.docs) == ["ben"]
    # After switching off, nothing reached the server with anna's token.
    assert {c["sub"] for c in r.claims[before:]} == {"ben"}
    r.only_persons()


@pytest.mark.req("SE-21", "FA-77")
def test_ass_28_a5_a_release_for_named_persons_calls_only_for_ben(tmp_path: Path) -> None:
    """ASS-28-A5: release "only named persons" with ben; anna and ben ask; only ben is called."""
    r = Rig(tmp_path, DOCS)
    release(r, "docs-archive", "search_documents", PERSONS)
    run(r.api.tool_settle("ada", "docs-archive", "search_documents", "ben", grant=True))
    assert r.offers("anna") == []
    [offer] = run(r.core.tool_offers("ben"))
    code = refused(r, "anna", "docs-archive", "search_documents", offer["pin"])
    assert code == "ASSIST-TOOLS-NOT-RELEASED"
    r.ask("ben")
    assert subjects(r.docs) == ["ben"]
    r.only_persons()


# The archive as an occasion rule asks it: newest documents, and one by its id.
SEARCH_IN = {
    "type": "object",
    "properties": {"ordering": {"type": "string"}, "page_size": {"type": "integer"}},
}
ID_IN = {"type": "object", "properties": {"id": {"type": "integer"}}, "required": ["id"]}
OCCASION_ARCHIVE = entry(
    "docs.archive",
    "mcp-docs",
    operation("search_documents", schema=SEARCH_IN),
    operation("get_document_metadata", schema=ID_IN),
    title="Archiv",
)
NAMES = {"correspondent": {17: "Lieferant Y"}, "document_type": {}, "tag": {9: "S"}}


def _added(minutes: int) -> str:
    return (START + timedelta(minutes=minutes)).isoformat()


class Occasions:
    """A rule of anna on the archive, checked by the due service through assist-api."""

    def __init__(self, r: Rig) -> None:
        self.r, self.store, self.chat = r, MemoryReminders(), MemoryWebChat()
        self.held: list[str] = []
        self.unreachable = 0
        # The archive: what each token may read; one document with tag S for anna.
        self.docs = [{"id": 5, "added": _added(1), "correspondent": 17, "tags": [9]}]
        self.readers = {5: {"anna"}}
        r.docs.structured = self._answer
        r.delegate("anna", occ.PURPOSE)
        card = occ.propose(
            "Rechnung prüfen",
            {"correspondent_id": 17, "tag_id": 9},
            "wiederkehrend",
            NAMES,
            catalog_id="docs.archive",
            lang="de",
        )
        assert isinstance(card, OccasionCard), card
        self.rid = run(occ.create(self.store, "anna", card, now=START, zone=BERLIN)).id

    def _answer(self, sub: str, tool: str, args: dict[str, Any]) -> dict[str, Any]:
        mine = [d for d in self.docs if sub in self.readers.get(int(str(d["id"])), set())]
        if tool == "get_document_metadata":
            return {"id": args["id"]}
        return {"results": mine}

    def tick(self, n: int) -> None:
        at = START + n * CHECK

        async def send(job: Job) -> bool:
            try:
                outcome = await occ.check(
                    self.store,
                    GateSource(self.r.api),
                    self.chat,
                    job,
                    now=at,
                    stopped=_free,
                    held_for=self.held.append,
                )
            except ToolError:
                # As the due service answers: 503, the job stays for the next round.
                self.unreachable += 1
                return False
            return outcome != "early"

        run(self.store.fire_due(at, send))

    def state(self) -> str:
        reminder: Reminder | None = run(self.store.get("anna", self.rid))
        assert reminder is not None
        return reminder.state

    def lines(self) -> list[str]:
        return [ln.text for ln in run(self.chat.lines("anna"))]


async def _free(owner: str) -> bool:
    return False


@pytest.mark.req("AR-05", "AR-13")
def test_ass_28_a6_an_uninstalled_server_is_gone_and_its_occasion_rules_are_held(
    tmp_path: Path,
) -> None:
    """ASS-28-A6: after the add-on is removed the server is not listed; its rules are held."""
    r = Rig(tmp_path, OCCASION_ARCHIVE, WIKI)
    run(r.api.tool_release("ada", "docs-archive", "search_documents", scope=ALL, reads_only=True))
    o = Occasions(r)
    o.tick(1)
    assert len(o.lines()) == 1 and o.state() == "geplant"
    calls = len(r.docs.calls)
    r.catalog(WIKI)
    # The administration and the person's page of capabilities: the server is gone.
    assert [s["server"] for s in run(r.api.tool_list("ada"))] == ["wiki-pages"]
    assert [s["server"] for s in run(r.api.tool_mine("anna"))] == []
    o.tick(2)
    assert o.state() == "angehalten" and o.held == ["anna"]
    # Exactly one notice that the rule waits, and no further call at the archive.
    o.tick(3)
    assert len(o.lines()) == 2 and o.lines()[-1].startswith("Ihre Erinnerung")
    assert len(r.docs.calls) == calls
    r.only_persons()


@pytest.mark.req("AR-05", "AR-13")
def test_ass_28_a6_without_a_valid_catalog_the_rule_waits_and_is_not_held(
    tmp_path: Path,
) -> None:
    """ASS-28-A6: the gate starts before the catalog is there; nothing is gone, the job stays."""
    r = Rig(tmp_path)
    o = Occasions(r)
    o.tick(1)
    # Unreachable, not uninstalled: no hold, no notice, nothing asked.
    assert o.state() == "geplant" and o.held == [] and o.lines() == []
    assert o.unreachable == 1 and r.docs.calls == []
    # A file that is no valid catalog changes nothing either.
    r.path.write_text("{", encoding="utf-8")
    r.now += 31
    o.tick(2)
    assert o.state() == "geplant" and o.lines() == []
    # Once the catalog is valid, the next check delivers.
    r.catalog(OCCASION_ARCHIVE)
    o.tick(3)
    assert o.state() == "geplant" and len(o.lines()) == 1
    r.only_persons()


@pytest.mark.req("AR-05", "AR-13")
def test_ass_28_a6_an_entry_dropped_for_a_name_clash_is_not_gone(tmp_path: Path) -> None:
    """ASS-28-A6: the catalog still names the entry, but it cannot be mapped: the job stays."""
    clash = entry("docs-archive", "mcp-wiki", operation("search_pages"), title="Zweites Archiv")
    r = Rig(tmp_path, OCCASION_ARCHIVE, clash)
    o = Occasions(r)
    o.tick(1)
    assert o.state() == "geplant" and o.held == [] and o.lines() == []
    assert o.unreachable == 1 and r.docs.calls == []
    r.catalog(OCCASION_ARCHIVE)
    o.tick(2)
    assert o.state() == "geplant" and len(o.lines()) == 1
    r.only_persons()


@pytest.mark.req("AR-05")
@pytest.mark.sector("E-02")
def test_ass_28_a7_a_changed_tool_rests_until_it_is_released_again(tmp_path: Path) -> None:
    """ASS-28-A7: a released tool changes its schema; the next call is locked until a release."""
    r = Rig(tmp_path, DOCS)
    release(r, "docs-archive", "search_documents")
    [offer] = run(r.core.tool_offers("anna"))
    wider = {
        "type": "object",
        "required": ["query"],
        "properties": {"query": {"type": "string"}, "everyone": {"type": "boolean"}},
    }
    changed = operation(
        "search_documents", title="Dokumente suchen", data_class="confidential", schema=wider
    )
    r.catalog(entry("docs.archive", "mcp-docs", changed, NOTE_OP, title="Archiv"))
    r.docs.tools[0] = {**LIVE_SEARCH, "inputSchema": wider}
    assert r.offers("anna") == []
    assert refused(r, "anna", "docs-archive", "search_documents", offer["pin"]) == (
        "ASSIST-TOOLS-CHANGED"
    )
    # Changing back to the server's old schema in the catalog alone does not unlock it either:
    # the live server must match what the catalog pins.
    r.catalog(DOCS)
    assert r.offers("anna") == []
    assert r.docs.calls == []
    # A new release of what is there now lifts the lock.
    r.catalog(entry("docs.archive", "mcp-docs", changed, NOTE_OP, title="Archiv"))
    release(r, "docs-archive", "search_documents")
    assert r.offers("anna") == ["docs-archive__search_documents"]
    r.only_persons()


# -- ASS-29: identity and rights of the person at every tool ---------------------


@pytest.mark.req("SE-02", "SE-04")
@pytest.mark.sector("E-05")
def test_ass_29_a1_anna_gets_her_marker_and_ben_the_refusal_of_the_archive(tmp_path: Path) -> None:
    """ASS-29-A1: anna and ben ask for D-a; the refusal for ben comes from the target system."""
    r = Rig(tmp_path, DOCS)
    release(r, "docs-archive", "search_documents")
    r.docs.answer = lambda sub, tool, args: "D-a: MARKE-D-A"
    r.docs.refusal = lambda sub, tool, args: None if sub == "anna" else "forbidden_or_not_found"
    assert "MARKE-D-A" in r.ask("anna")["text"]
    with pytest.raises(ToolError) as no:
        r.ask("ben")
    assert no.value.code == "ASSIST-TOOLS-DENIED" and "ASSIST-TOOLS-DENIED" in CATALOG
    assert subjects(r.docs) == ["anna", "ben"]
    r.only_persons()


@pytest.mark.req("SE-02", "SE-04")
def test_ass_29_a2_the_vector_store_decides_for_each_person_the_same_way(tmp_path: Path) -> None:
    """ASS-29-A2: as A1 for Q-a in the vector store."""
    r = Rig(tmp_path, VECTORS)
    release(r, "knowledge-vectors", "search_vectors")
    r.vectors.answer = lambda sub, tool, args: "Q-a: MARKE-Q-A"
    r.vectors.refusal = lambda sub, tool, args: None if sub == "anna" else "forbidden_or_not_found"

    def ask(person: str) -> dict[str, Any]:
        [o] = run(r.core.tool_offers(person))
        return dict(
            run(r.core.tool_call(person, o["server"], o["tool"], o["pin"], {"query": "Q-a"}))
        )

    assert "MARKE-Q-A" in ask("anna")["text"]
    with pytest.raises(ToolError) as no:
        ask("ben")
    assert no.value.code == "ASSIST-TOOLS-DENIED"
    assert subjects(r.vectors) == ["anna", "ben"]
    r.only_persons()


@pytest.mark.req("SE-02", "SE-04", "SE-21")
def test_ass_29_a3_the_token_at_the_server_has_one_audience_and_the_persons_subject(
    tmp_path: Path,
) -> None:
    """ASS-29-A3: one audience (the server's), anna's subject, the core's realm, the gate."""
    r = Rig(tmp_path, DOCS, WIKI)
    release(r, "docs-archive", "search_documents")
    r.ask("anna")
    for claims in r.claims:
        assert claims["aud"] == "mcp-docs"  # one string, not a list
        assert (claims["sub"], claims["iss"], claims["azp"]) == ("anna", ISSUER, GATE[0])
    # A provider that adds a second audience gets no call at all.
    r.kc.extra_audience = "mcp-wiki"
    calls = len(r.docs.calls)
    run(r.api.tool_release("ada", "wiki-pages", "search_pages", scope=ALL, reads_only=True))
    assert r.offers("ben") == []
    assert len(r.docs.calls) == calls and r.wiki.calls == []
    r.only_persons()


@pytest.mark.req("SE-03", "SE-02")
def test_ass_29_a5_without_her_grant_nothing_is_called_and_no_service_account_steps_in(
    tmp_path: Path,
) -> None:
    """ASS-29-A5: no grant: no call, the tools come marked for the grant card, no fallback."""
    r = Rig(tmp_path, DOCS)
    release(r, "docs-archive", "search_documents")
    run(r.api.revoke("anna"))
    offers = run(r.core.tool_offers("anna"))
    # The released tools stay known to her assistant, marked: the grant is missing.
    assert [(o["tool"], o.get("grant")) for o in offers] == [("search_documents", "missing")]
    assert PlatformTool.from_json(offers[0]).grant_missing
    # A call the core makes anyway fails at the gate, before any token exists.
    with pytest.raises(GrantMissingError) as no:
        run(
            r.core.tool_call(
                "anna", "docs-archive", "search_documents", offers[0]["pin"], {"query": "D-a"}
            )
        )
    assert no.value.code == "ASSIST-GRANT-MISSING"
    assert r.claims == [] and r.docs.lists == 0 and r.docs.calls == []
    # With a grant the offer carries no mark.
    assert all("grant" not in o for o in run(r.core.tool_offers("ben")))
    r.only_persons()


# -- ASS-30: writing tools with confirmation and log ------------------------------


@pytest.mark.req("SE-22", "SE-52", "AR-16")
def test_ass_30_a2_a_confirmed_write_is_logged_with_the_servers_correlation_id(
    tmp_path: Path,
) -> None:
    """ASS-30-A2: anna confirms; the row names person, tool, target, time, outcome, no content."""
    r = archive(tmp_path)
    offer = offered_tag(r, "anna")
    card = run(r.core.tool_prepare("anna", "docs-archive", "set_tag", offer["pin"], TAG))["card"]
    out = run(r.core.tool_confirm("anna", card))
    assert out["outcome"] == "done"
    assert [c for c in r.docs.calls if c[1] == "set_tag"] == [("anna", "set_tag", TAG)]
    [row] = [a for a in r.audit if a["operation"] == "set_tag"]
    validate_event(row)
    assert (row["sub"], row["object_ref"], row["result"]) == (
        "anna",
        {"type": "document", "id": "D-a"},
        "allowed",
    )
    assert row["service_account"] is None and row["identity_kind"] == "person"
    # The same correlation id reached the tool server with the call.
    [(_, header, _)] = [t for t in r.docs.traces if t[1]]
    assert header == row["correlation_id"] == out["correlation_id"]
    assert "Steuerpruefung" not in str(row) and "eyJ" not in str(row)
    r.only_persons()


@pytest.mark.req("SE-22", "SE-02")
def test_ass_30_a3_bens_confirmation_is_refused_by_the_archive_and_logged_as_denied(
    tmp_path: Path,
) -> None:
    """ASS-30-A3: ben confirms the same call on D-a; the archive refuses; the row says denied."""
    r = archive(tmp_path)
    offer = offered_tag(r, "ben")
    card = run(r.core.tool_prepare("ben", "docs-archive", "set_tag", offer["pin"], TAG))["card"]
    out = run(r.core.tool_confirm("ben", card))
    assert (out["outcome"], out["code"]) == ("refused", "ASSIST-TOOLS-DENIED")
    assert "ASSIST-TOOLS-DENIED" in CATALOG
    [row] = [a for a in r.audit if a["operation"] == "set_tag"]
    assert (row["sub"], row["result"], row["error_code"]) == (
        "ben",
        "denied",
        "ASSIST-TOOLS-DENIED",
    )
    r.only_persons()


# -- ASS-02, ASS-03, ASS-15 at the tool servers -------------------------------------


@pytest.mark.req("AR-10", "SE-02")
def test_ass_02_a3_bens_call_carries_bens_subject_and_never_annas_document(tmp_path: Path) -> None:
    """ASS-02-A3: anna and ben both granted; ben's call carries ben's subject; no D-a for him."""
    r = Rig(tmp_path, DOCS)
    release(r, "docs-archive", "search_documents")
    r.docs.answer = lambda sub, tool, args: "D-a: MARKE-D-A" if sub == "anna" else "nichts"
    assert "MARKE-D-A" in r.ask("anna")["text"]
    out = r.ask("ben")
    assert "MARKE-D-A" not in out["text"] and r.claims[-1]["sub"] == "ben"
    r.only_persons()


READER = "archive-reader"


@pytest.mark.req("SE-02", "AR-10")
def test_ass_03_a2_a_withdrawn_role_counts_at_the_next_question_without_a_restart(
    tmp_path: Path,
) -> None:
    """ASS-03-A2: cem loses the reading role in the identity provider; D-alle leaves the room."""
    search = {**SEARCH_OP, "rights_check": "server_and_check_access"}
    check = operation("check_access", effect="check")
    r = Rig(tmp_path, entry("docs.archive", "mcp-docs", search, check, title="Archiv"))
    release(r, "docs-archive", "search_documents")
    r.delegate("cem", "assist.room-check")
    r.kc.roles = {"anna": [READER], "cem": [READER]}
    item = {"type": "document", "id": "D-alle", "title": "MARKE-D-ALLE"}
    r.docs.answer = lambda sub, tool, args: "D-alle"

    def structured(sub: str, tool: str, args: dict[str, Any]) -> dict[str, Any]:
        if tool != "check_access":
            return {"items": [item]}
        # The archive decides by the roles in the token it just received.
        roles = r.claims[-1].get("realm_access", {}).get("roles", [])
        rows = [{**res, "allowed": READER in roles} for res in args["resources"]]
        return {"results": rows}

    r.docs.structured = structured
    room = RoomContext("group", ("cem",), 2)

    def ask() -> dict[str, Any]:
        [o] = run(r.core.tool_offers("anna"))
        return dict(
            run(
                r.core.tool_call(
                    "anna",
                    o["server"],
                    o["tool"],
                    o["pin"],
                    {"query": "D-alle"},
                    room=room,
                    question=Question.new("web:room:" + "a" * 32),
                )
            )
        )

    link = r.link
    assert "MARKE-D-ALLE" in ask()["text"]
    r.kc.roles["cem"] = []
    out = ask()
    assert "MARKE-D-ALLE" not in out["text"] and out["withheld"] is True
    # Same gate, no new configuration: cem's check ran with a token fresh from the provider.
    assert r.link is link
    assert [c["sub"] for c in r.claims if c.get("realm_access")][-1] == "cem"
    r.only_persons()


@pytest.mark.req("SE-02", "SE-03")
def test_ass_15_a6_the_occasion_check_arrives_with_annas_token_for_one_audience(
    tmp_path: Path,
) -> None:
    """ASS-15-A6: the archive sees anna's subject, exactly one audience, no service account."""
    r = Rig(tmp_path, OCCASION_ARCHIVE)
    o = Occasions(r)
    o.tick(1)
    asked = [c for c in r.claims if c["aud"] == "mcp-docs"]
    assert asked and {c["sub"] for c in asked} == {"anna"}
    assert {(c["azp"], c["iss"]) for c in asked} == {(GATE[0], ISSUER)}
    assert {tool for _, tool, _ in r.docs.calls} == {"search_documents", "get_document_metadata"}
    r.only_persons()


def test_the_rig_refuses_a_token_that_reached_another_server_than_its_audience(
    tmp_path: Path,
) -> None:
    """The proof of `only_persons`: a token for mcp-wiki that reaches mcp-docs is caught."""
    r = Rig(tmp_path, DOCS)
    release(r, "docs-archive", "search_documents")
    r.ask("anna")
    r.only_persons()
    audience, claims = r.received[-1]
    r.received[-1] = (audience, {**claims, "aud": "mcp-wiki"})
    with pytest.raises(AssertionError):
        r.only_persons()


# -- a tool server that cannot be used now ----------------------------------------


@pytest.mark.req("AR-05", "FA-76")
@pytest.mark.parametrize(
    ("fault", "code", "cause"),
    [
        ("down", "ASSIST-TOOLS-UNREACHABLE", "ConnectError"),
        ("404", "ASSIST-TOOLS-PROTOCOL", "HTTP 404"),
        ("502", "ASSIST-TOOLS-FAILED", "HTTP 502"),
    ],
)
def test_a_server_that_cannot_be_reached_is_logged_and_its_tools_are_named_as_away(
    tmp_path: Path, caplog: pytest.LogCaptureFixture, fault: str, code: str, cause: str
) -> None:
    """The operator finds the server and the failure; the turn knows the tool and the reason."""
    r = Rig(tmp_path, DOCS, WIKI)
    release(r, "docs-archive", "search_documents")
    release(r, "wiki-pages", "search_pages")
    if fault == "down":
        r.docs.down = True
    else:
        r.docs.status = int(fault)
    offers = {o["tool"]: PlatformTool.from_json(o) for o in run(r.core.tool_offers("anna"))}
    assert offers["search_documents"].unavailable == code
    assert not offers["search_documents"].grant_missing
    # The other server is offered as always.
    assert offers["search_pages"].unavailable == ""
    [line] = [x for x in caplog.records if x.name == "assist.tools"]
    assert line.levelname == "WARNING"
    assert line.getMessage() == f"tool server docs-archive cannot be used now: {code} ({cause})"
    r.only_persons()


@pytest.mark.req("AR-05")
def test_a_server_that_fails_at_the_call_is_logged_without_content(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    r = Rig(tmp_path, DOCS)
    release(r, "docs-archive", "search_documents")
    [offer] = run(r.core.tool_offers("anna"))
    assert caplog.records == [] or not [x for x in caplog.records if x.name == "assist.tools"]
    r.docs.down = True
    args = {"query": "Kuendigung Meier"}
    with pytest.raises(ToolError) as no:
        run(r.core.tool_call("anna", offer["server"], offer["tool"], offer["pin"], args))
    assert no.value.code == "ASSIST-TOOLS-UNREACHABLE"
    [line] = [x for x in caplog.records if x.name == "assist.tools"]
    assert "docs-archive" in line.getMessage() and "ConnectError" in line.getMessage()
    assert "Meier" not in caplog.text and "anna" not in line.getMessage()
