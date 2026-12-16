"""Company profile (FA-44): a maintained, versioned source that is part of every mandate.

The profile holds products, locations, business hours, holidays, house style
and glossary. Like a mandate, a change takes effect only after approval of its
digest, by a second person while the platform's four-eyes setting is on
(ADR 0071). Every run takes the approved profile named by
its mandate and names both digests.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import jsonschema
import yaml

from app.core import four_eyes
from app.core.governance import Chain
from app.core.mandate import MandateError, MandateStore, digest

_TEXT = {"type": "string", "minLength": 1, "maxLength": 500}
_LIST = {"type": "array", "items": _TEXT, "maxItems": 200}

PROFILE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["apiVersion", "kind", "metadata", "spec"],
    "properties": {
        "apiVersion": {"const": "assist.papaia/v1"},
        "kind": {"const": "CompanyProfile"},
        "metadata": {
            "type": "object",
            "additionalProperties": False,
            "required": ["name"],
            "properties": {"name": {"type": "string", "pattern": "^[a-z0-9][a-z0-9-]{0,62}$"}},
        },
        "spec": {
            "type": "object",
            "additionalProperties": False,
            "required": ["company", "hours"],
            "properties": {
                "company": _TEXT,
                "products": _LIST,
                "locations": _LIST,
                "hours": _TEXT,
                "holidays": _LIST,
                "style": {"type": "string", "maxLength": 4000},
                "glossary": {"type": "object", "additionalProperties": _TEXT, "maxProperties": 500},
            },
        },
    },
}


class ProfileError(ValueError):
    def __init__(self, message: str, code: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass
class _Versions:
    bodies: dict[str, dict[str, Any]] = field(default_factory=dict)
    authors: dict[str, str] = field(default_factory=dict)
    effective: str | None = None


class ProfileStore:
    def __init__(
        self,
        *,
        catalog: four_eyes.CatalogSource = four_eyes.no_catalog,
        chain: Chain | None = None,
    ) -> None:
        self._p: dict[str, _Versions] = {}
        self.catalog = catalog
        self.chain = chain if chain is not None else Chain()

    def propose(self, text: str, *, author: str) -> str:
        data = yaml.safe_load(text)
        try:
            jsonschema.validate(data, PROFILE_SCHEMA)
        except jsonschema.ValidationError as exc:
            raise ProfileError(f"schema: {exc.message}", "ASSIST-PROFILE-SCHEMA") from exc
        d = digest(data)
        v = self._p.setdefault(data["metadata"]["name"], _Versions())
        v.bodies[d] = data
        v.authors[d] = author
        return d

    def approve(self, name: str, version: str, *, approver: str) -> None:
        v = self._p.get(name)
        if v is None or version not in v.bodies:
            raise ProfileError("no such profile version", "ASSIST-PROFILE-UNKNOWN-VERSION")
        decision = four_eyes.person_rule(
            self.catalog, requester=v.authors[version], approver=approver
        )
        if not decision.allowed:
            raise ProfileError(
                "the author cannot approve the own change while four eyes are on",
                "ASSIST-MANDATE-SELF-APPROVAL",
            )
        v.effective = version
        facts = {"version": version}
        if decision.self_approval:
            facts[four_eyes.SELF_APPROVAL_FACT] = "true"
        self.chain.append("profile.approved", actor=approver, subject=name, facts=facts)

    def effective(self, name: str) -> tuple[str, dict[str, Any]] | None:
        v = self._p.get(name)
        if v is None or v.effective is None:
            return None
        return v.effective, v.bodies[v.effective]


@dataclass(frozen=True)
class RunContext:
    mandate_digest: str
    profile_digest: str
    instruction: str
    profile: dict[str, Any]


def run_context(mandates: MandateStore, profiles: ProfileStore, name: str) -> RunContext:
    """What a run of assistant `name` works with; no run without both approvals."""
    mandate = mandates.mandate(name)
    version = mandates.effective(name)
    if mandate is None or version is None:
        raise MandateError("no approved mandate", "ASSIST-MANDATE-UNKNOWN-VERSION")
    prof = profiles.effective(mandate["spec"]["companyProfile"])
    if prof is None:
        raise ProfileError("no approved company profile", "ASSIST-PROFILE-UNKNOWN-VERSION")
    return RunContext(version, prof[0], mandate["spec"]["instruction"], prof[1]["spec"])
