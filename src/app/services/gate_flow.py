"""assist-gate towards papaia Flow: list, release, start (ADR 0029, ADR 0059).

Flow says which workflows the person may start from a conversation (its
assistant channel, Flow ADR 0150); the gate asks it with the person's own
token for the audience of Flow, exchanged from the grant the person gave
(ADR 0027). A workflow Flow has not released for the conversation is never
listed, released or started here. The organisation releases each workflow for
the assistant as well; a release holds the pin of what was released, so a
workflow that changed falls out until it is released again. No token of Flow
leaves the gate: assist-core gets the offers and the id of a run.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any, Protocol

import httpx
import jsonschema

from app.auth.registry_grant import GrantMissingError, RegistryGrants
from app.core.turn_gate import SourceUnavailableError
from app.core.workflow_start import Draft, Offer, WorkflowError, label, offer_from, pin_of

LIST = "/api/v1/workflows"
CHANNEL = "conversation"
LIST_QUERY = {"startable": "true", "channel": CHANNEL}
# The chat trigger's example phrases; Flow's conversation list does not carry them.
EXAMPLES = "/api/v1/exposed/workflows"
RUNS = "/api/v1/runs"
# Flow's one answer for a workflow that is missing, not shared or not startable.
NOT_STARTABLE = "FLOW-CONVERSATION-NOT-STARTABLE"


class Releases(Protocol):
    """Which workflows the organisation released for the assistant, with their pin."""

    async def pins(self) -> dict[str, str]: ...

    async def put(self, workflow: str, pin: str, by: str) -> None: ...

    async def delete(self, workflow: str, by: str) -> None: ...


class MemoryReleases:
    def __init__(self) -> None:
        self.rows: dict[str, str] = {}
        self.events: list[tuple[str, str, str]] = []

    async def pins(self) -> dict[str, str]:
        return dict(self.rows)

    async def put(self, workflow: str, pin: str, by: str) -> None:
        self.rows[workflow] = pin
        self.events.append(("workflow.released", by, workflow))

    async def delete(self, workflow: str, by: str) -> None:
        if self.rows.pop(workflow, None) is not None:
            self.events.append(("workflow.withdrawn", by, workflow))


class FlowLink:
    def __init__(
        self,
        http: httpx.AsyncClient,
        grants: RegistryGrants,
        releases: Releases,
        *,
        audience: str = "flow",
        scope: str = "",
    ) -> None:
        self.http, self.grants, self.releases, self.audience = http, grants, releases, audience
        grants.allow(audience, scope or f"aud-{audience}")
        # Asked with "workflow.start" before a start; set by the service.
        self.stopped: Callable[[str], Awaitable[bool]] | None = None

    async def _bearer(self, person: str) -> dict[str, str]:
        return {"Authorization": f"Bearer {await self.grants.token(person, self.audience)}"}

    async def _entries(self, person: str, *, phrases: bool = True) -> list[dict[str, Any]]:
        """Flow's conversation list for the person, with the phrases of each release."""
        headers = await self._bearer(person)
        try:
            r = await self.http.get(LIST, params=LIST_QUERY, headers=headers)
        except httpx.HTTPError:
            raise WorkflowError("ASSIST-WORKFLOW-UNREACHABLE") from None
        if r.status_code != httpx.codes.OK:
            raise WorkflowError("ASSIST-WORKFLOW-REFUSED")
        found = r.json().get("workflows", [])
        entries = [e for e in found if isinstance(e, dict)] if isinstance(found, list) else []
        known = await self._examples(headers) if phrases else {}
        return [
            {**e, "examples": known.get((e.get("workflow"), e.get("digest")), [])} for e in entries
        ]

    async def _examples(self, headers: dict[str, str]) -> dict[tuple[Any, Any], list[Any]]:
        """Example phrases per workflow and release; none when Flow does not give them.

        They only help to match a message. The pin does not cover them: the
        digest of the release does, so a missing list changes no release.
        """
        try:
            r = await self.http.get(EXAMPLES, headers=headers)
            found = r.json().get("workflows", []) if r.status_code == httpx.codes.OK else []
        except (httpx.HTTPError, ValueError, AttributeError):
            return {}
        out: dict[tuple[Any, Any], list[Any]] = {}
        for e in found if isinstance(found, list) else []:
            if isinstance(e, dict) and isinstance(e.get("examples"), list):
                out[(e.get("workflow"), e.get("digest"))] = e["examples"]
        return out

    async def offers(self, person: str) -> list[dict[str, Any]]:
        """Entries the person may start, released unchanged and fit to be offered."""
        pins = await self.releases.pins()
        return [
            e
            for e in await self._entries(person)
            if offer_from(e) is not None and pins.get(str(e.get("workflow"))) == pin_of(e)
        ]

    async def mine(self, person: str) -> list[dict[str, Any]]:
        """For the person's own page: what they may start and how to ask for it."""
        offers = [offer_from(e) for e in await self.offers(person)]
        return [{"title": o.title, "examples": list(o.phrases)[:3]} for o in offers if o]

    async def listed(self, person: str) -> list[dict[str, Any]]:
        """For the page of the organisation: every entry with its state, no schema."""
        pins = await self.releases.pins()
        out = []
        for e in await self._entries(person):
            name = str(e.get("workflow"))
            out.append(
                {
                    "workflow": name,
                    "title": label(e.get("title")) or name,
                    "released": pins.get(name) == pin_of(e),
                    "changed": name in pins and pins[name] != pin_of(e),
                    "offerable": offer_from(e) is not None,
                }
            )
        return out

    async def release(self, person: str, workflow: str, *, on: bool) -> None:
        if not on:
            await self.releases.delete(workflow, person)
            return
        entry = next(
            (e for e in await self._entries(person) if e.get("workflow") == workflow), None
        )
        if entry is None or offer_from(entry) is None:
            raise WorkflowError("ASSIST-WORKFLOW-NOT-RELEASED")
        await self.releases.put(workflow, pin_of(entry), person)

    async def _halted(self) -> bool:
        """An emergency stop for starts; unreadable stops count as set (FA-73)."""
        if self.stopped is None:
            return False
        try:
            return await self.stopped("workflow.start")
        except Exception:  # noqa: BLE001 - whatever keeps the stops unread closes the way
            return True

    async def start(self, person: str, draft: Draft) -> str:
        # The core asks the stops before the card and at the yes; the gate asks again.
        if await self._halted():
            raise WorkflowError("ASSIST-GATE-STOPPED")
        # The pin does not cover the phrases: the start needs no second question.
        entries = await self._entries(person, phrases=False)
        entry = next((e for e in entries if e.get("workflow") == draft.workflow), None)
        released = (await self.releases.pins()).get(draft.workflow)
        if entry is None or released is None:
            raise WorkflowError("ASSIST-WORKFLOW-NOT-RELEASED")
        if pin_of(entry) != draft.pin or released != draft.pin or offer_from(entry) is None:
            raise WorkflowError("ASSIST-WORKFLOW-CHANGED")
        try:
            # Flow's REST start does not check the input itself.
            jsonschema.validate(
                draft.values, {**entry["input_schema"], "additionalProperties": False}
            )
        except jsonschema.ValidationError:
            raise WorkflowError("ASSIST-TOOL-ARGUMENTS") from None
        headers = {**await self._bearer(person), "Idempotency-Key": draft.key}
        # On the assistant channel Flow checks again that the workflow is
        # startable there and starts the run as the person (FLO-39).
        body = {"workflow": draft.workflow, "input": draft.values, "channel": CHANNEL}
        try:
            r = await self.http.post(RUNS, json=body, headers=headers)
        except httpx.HTTPError:
            raise WorkflowError("ASSIST-WORKFLOW-UNREACHABLE") from None
        if r.status_code == httpx.codes.FORBIDDEN and _code(r) == NOT_STARTABLE:
            raise WorkflowError("ASSIST-WORKFLOW-NOT-RELEASED")
        if r.status_code != httpx.codes.CREATED:
            raise WorkflowError("ASSIST-WORKFLOW-REFUSED")
        return str(r.json().get("run_id", ""))


class NoFlow:
    """The gate's answers while Flow is not installed (ASS-31-A4, ADR 0065).

    Nothing is listed or offered and nothing leaves the gate: no token is
    exchanged. A release or a start gets the same neutral answer as a workflow
    the organisation has not released; withdrawing a release changes nothing.
    """

    async def offers(self, person: str) -> list[dict[str, Any]]:
        return []

    async def mine(self, person: str) -> list[dict[str, Any]]:
        return []

    async def listed(self, person: str) -> list[dict[str, Any]]:
        return []

    async def release(self, person: str, workflow: str, *, on: bool) -> None:
        if on:
            raise WorkflowError("ASSIST-WORKFLOW-NOT-RELEASED")

    async def start(self, person: str, draft: Draft) -> str:
        raise WorkflowError("ASSIST-WORKFLOW-NOT-RELEASED")


def _code(r: httpx.Response) -> str:
    try:
        found = r.json()
    except ValueError:
        return ""
    return str(found.get("code", "")) if isinstance(found, dict) else ""


class Drafts(Protocol):
    async def get(self, assistant: str, room: str) -> Draft | None: ...

    async def put(self, assistant: str, room: str, draft: Draft | None) -> None: ...


class MemoryDrafts:
    def __init__(self) -> None:
        self.rows: dict[tuple[str, str], str] = {}

    async def get(self, assistant: str, room: str) -> Draft | None:
        raw = self.rows.get((assistant, room))
        return Draft.from_json(raw) if raw else None

    async def put(self, assistant: str, room: str, draft: Draft | None) -> None:
        if draft is None:
            self.rows.pop((assistant, room), None)
        else:
            self.rows[(assistant, room)] = draft.to_json()


class FlowCalls(Protocol):
    async def flow_offers(self, person: str) -> list[dict[str, Any]]: ...

    async def flow_start(self, person: str, draft: Draft) -> str: ...


class GateWorkflows:
    """The turn's port: offers and start through the gate, drafts in assist-db."""

    def __init__(self, gate: FlowCalls, person: str, drafts: Drafts, *, assistant: str) -> None:
        self.gate, self.person, self.drafts, self.assistant = gate, person, drafts, assistant

    async def offered(self) -> list[Offer]:
        try:
            entries = await self.gate.flow_offers(self.person)
        except (WorkflowError, GrantMissingError) as exc:
            raise SourceUnavailableError(exc.code) from None
        return [o for o in (offer_from(e) for e in entries) if o is not None]

    async def draft(self, room: str) -> Draft | None:
        return await self.drafts.get(self.assistant, room)

    async def keep(self, room: str, draft: Draft | None) -> None:
        await self.drafts.put(self.assistant, room, draft)

    async def start(self, draft: Draft) -> str:
        return await self.gate.flow_start(self.person, draft)
