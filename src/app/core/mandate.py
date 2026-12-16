"""Mandate: a versioned YAML file with JSON schema, digest and approval (FA-71, AR-05).

The mandate fixes the instruction, sources, channels, roles, levels and the
tools with their schema hash. A change takes effect only after approval of
exactly that digest: by a second person while the platform's four-eyes
setting is on, else the author may approve and the chain records the
self-approval (ADR 0071). Runs name the digest of the mandate
they ran under. Instruction texts come only from the approved mandate; there
is no field that loads text from elsewhere (AR-13).
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, cast

import jsonschema
import yaml

from app.core import four_eyes
from app.core.governance import Chain
from app.core.levels import ACTION_TYPES, Ceilings, LevelError, Limits, validate_setting

API_VERSION = "assist.papaia/v1"

_NAME = {"type": "string", "pattern": "^[a-z0-9][a-z0-9-]{0,62}$"}
_ID = {"type": "string", "minLength": 1, "maxLength": 200}

SCHEMA: dict[str, Any] = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "type": "object",
    "additionalProperties": False,
    "required": ["apiVersion", "kind", "metadata", "spec"],
    "properties": {
        "apiVersion": {"const": API_VERSION},
        "kind": {"const": "Mandate"},
        "metadata": {
            "type": "object",
            "additionalProperties": False,
            "required": ["name", "principal", "responsible"],
            "properties": {
                "name": _NAME,
                "principal": {
                    "type": "string",
                    "pattern": "^(person|team|function):[a-z0-9][a-z0-9._-]*$",
                },
                "responsible": {"type": "string", "minLength": 1, "pattern": "\\S"},
            },
        },
        "spec": {
            "type": "object",
            "additionalProperties": False,
            "required": [
                "displayName",
                "disclosure",
                "instruction",
                "companyProfile",
                "sources",
                "channels",
            ],
            "properties": {
                "displayName": {"type": "string", "minLength": 1, "maxLength": 60},
                "disclosure": {"type": "boolean"},
                "strictness": {"enum": ["standard", "strict_local"]},
                "instruction": {"type": "string", "minLength": 1, "maxLength": 20000},
                "companyProfile": _NAME,
                "sources": {"type": "array", "items": _ID, "uniqueItems": True},
                "channels": {"type": "array", "items": _ID, "uniqueItems": True},
                "roles": {"type": "array", "items": _ID, "uniqueItems": True},
                "levels": {
                    "type": "object",
                    "additionalProperties": {"type": "integer", "minimum": 0, "maximum": 5},
                },
                "tools": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "additionalProperties": False,
                        "required": ["name", "schema"],
                        "properties": {
                            "name": _ID,
                            "description": {"type": "string", "maxLength": 2000},
                            "schema": {"type": "object"},
                        },
                    },
                },
            },
        },
    },
}


class MandateError(ValueError):
    def __init__(self, message: str, code: str) -> None:
        super().__init__(message)
        self.code = code


def _canonical(value: object) -> bytes:
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()


def digest(mandate: Mapping[str, object]) -> str:
    return "sha256:" + hashlib.sha256(_canonical(mandate)).hexdigest()


def tool_hash(schema: Mapping[str, object], description: str = "") -> str:
    return "sha256:" + hashlib.sha256(_canonical({"d": description, "s": schema})).hexdigest()


def load_mandate(text: str, *, ceilings: Ceilings, limits: Limits | None = None) -> dict[str, Any]:
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise MandateError(f"not valid YAML: {exc}", "ASSIST-MANDATE-SCHEMA") from exc
    try:
        jsonschema.validate(data, SCHEMA)
    except jsonschema.ValidationError as exc:
        raise MandateError(f"schema: {exc.message}", "ASSIST-MANDATE-SCHEMA") from exc
    mandate = cast(dict[str, Any], data)
    spec = mandate["spec"]
    if spec["disclosure"] is not True:
        raise MandateError("the AI disclosure cannot be switched off", "ASSIST-MANDATE-DISCLOSURE")
    if spec.get("strictness") == "strict_local":
        check_strict_local(spec)
    lim = limits or Limits(flow=True, model_fit=True)
    for name, level in spec.get("levels", {}).items():
        action = ACTION_TYPES.get(name)
        if action is None:
            raise MandateError(f"unknown action type {name}", "ASSIST-MANDATE-UNKNOWN-ACTION")
        try:
            validate_setting(action, level, ceilings, lim)
        except LevelError as exc:
            raise MandateError(str(exc), exc.code) from exc
    return mandate


# Channels run by a third party (channel profiles, docs/kanaele).
THIRD_PARTY_CHANNELS = frozenset({"teams", "slack"})
SENDING = ("mail.send_external", "mail.send_internal", "calendar.invite")
APPROVAL_LEVEL = 3


def check_strict_local(spec: Mapping[str, Any]) -> None:
    """DS-10: local models only, no third-party channel, no sending without approval."""
    third = set(spec["channels"]) & THIRD_PARTY_CHANNELS
    if third:
        raise MandateError(
            f"strictly local: no third-party channel ({sorted(third)})",
            "ASSIST-MANDATE-STRICT-LOCAL",
        )
    for name in SENDING:
        if spec.get("levels", {}).get(name, 0) > APPROVAL_LEVEL:
            raise MandateError(
                f"strictly local: {name} only after approval", "ASSIST-MANDATE-STRICT-LOCAL"
            )


def strict_local(mandate: Mapping[str, Any]) -> bool:
    return bool(mandate["spec"].get("strictness") == "strict_local")


@dataclass
class _Entry:
    versions: dict[str, dict[str, Any]] = field(default_factory=dict)
    authors: dict[str, str] = field(default_factory=dict)
    effective: str | None = None


class MandateStore:
    """In-memory store; the database repository keeps the same contract."""

    def __init__(
        self,
        *,
        catalog: four_eyes.CatalogSource = four_eyes.no_catalog,
        chain: Chain | None = None,
    ) -> None:
        self._entries: dict[str, _Entry] = {}
        self.catalog = catalog
        self.chain = chain if chain is not None else Chain()

    def propose(self, text: str, *, author: str, ceilings: Ceilings) -> str:
        mandate = load_mandate(text, ceilings=ceilings)
        d = digest(mandate)
        entry = self._entries.setdefault(mandate["metadata"]["name"], _Entry())
        entry.versions[d] = mandate
        entry.authors[d] = author
        return d

    def approve(self, name: str, version: str, *, approver: str) -> None:
        entry = self._entries.get(name)
        if entry is None or version not in entry.versions:
            raise MandateError("no such mandate version", "ASSIST-MANDATE-UNKNOWN-VERSION")
        decision = four_eyes.person_rule(
            self.catalog, requester=entry.authors[version], approver=approver
        )
        if not decision.allowed:
            raise MandateError(
                "the author cannot approve the own change while four eyes are on",
                "ASSIST-MANDATE-SELF-APPROVAL",
            )
        entry.effective = version
        facts = {"version": version}
        if decision.self_approval:
            facts[four_eyes.SELF_APPROVAL_FACT] = "true"
        self.chain.append("mandate.approved", actor=approver, subject=name, facts=facts)

    def effective(self, name: str) -> str | None:
        entry = self._entries.get(name)
        return entry.effective if entry else None

    def mandate(self, name: str) -> dict[str, Any] | None:
        entry = self._entries.get(name)
        if entry is None or entry.effective is None:
            return None
        return entry.versions[entry.effective]

    def tool_allowed(self, name: str, tool: str, schema_hash: str) -> bool:
        mandate = self.mandate(name)
        if mandate is None:
            return False
        for t in mandate["spec"].get("tools", []):
            if t["name"] == tool:
                return tool_hash(t["schema"], t.get("description", "")) == schema_hash
        return False
