"""Fixed texts of the conversation's error states in pattern 8 (ASS-46, F-ASS-06, RE-70).

A message in the conversation has three parts in a fixed order: what happened
(one sentence, followed by a sentence of the kit's closed list of
consequences), exactly one next step, and "Kennung: <correlation id>". The
module's texts live in `messages/codes.<lang>.yaml`; every entry passes the
kit's schema of pattern 8 (`papaia_kit.errors.check_code_text`), so a free
consequence text or a second action cannot get in. Codes of the kit
(`PK-UPSTREAM-001`) take the kit's own texts; `PK-SESSION-EXPIRED` takes the
kit's fixed text of the state "session expired" (interface spec 2.4).

A line of the conversation holds the code, the correlation id and the values
of the code's placeholders, never a text: the message is built in the
person's language when it is shown. The module's own placeholders
(`VALUES`: the integration's name from the catalog, the topic of the fixed
list of blocked topics, the number of open reminders) are filled from
server-side values only, checked on the way in and escaped in the window; a
code without the value of one of its placeholders is not shown. The kit's
schema of pattern 8 knows only `{contact}` and `{role}`, so the module checks
the sentence of a text with its own placeholders replaced by a stand-in.

A code may name one next step as a button (`actions`): its label and a target
of the closed list `TARGETS`. The window resolves the target (the module's
delegation page, a page of My area from the catalog); without it the todo
sentence alone is the next step. `grant` is the module's own page to grant or renew
the delegation (F-ASS-07).
"""

from __future__ import annotations

import functools
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, urlencode

import yaml
from papaia_kit.errors import (
    check_code_text,
    consequence_text,
    display_text,
    find_forbidden_patterns,
    has_hidden_characters,
    is_well_formed_code,
    load_catalog,
    normalize_correlation_id,
)
from papaia_kit.ui import messages as kit_messages

MESSAGES = Path(__file__).resolve().parent / "messages"
LANGUAGES = ("de", "en")
SESSION_EXPIRED = "PK-SESSION-EXPIRED"
CORE_DOWN = "PK-UPSTREAM-001"
KIT_CODES = (CORE_DOWN,)
MAX_NOTE = 300
_SENTENCE = re.compile(r"(?<=[.!?])\s+")
_PLACEHOLDER = re.compile(r"\{[a-z_]+\}")
_NAMES = re.compile(r"\{([a-z_]+)\}")
# The module's own placeholders and the shape of their values; braces never.
VALUES = {
    "integration": re.compile(r"[^{}]{1,80}"),
    "topic": re.compile(r"[^{}]{1,80}"),
    "n": re.compile(r"[1-9][0-9]{0,3}"),
}
# What stands in for a value when the kit checks the sentence of a text.
_STAND_IN = {"integration": "X", "topic": "X", "n": "1"}
# Targets of a next step: the module's own page or a page of My area.
TARGETS = frozenset({"grant", "me:reminders", "me:notifications"})
MAX_LABEL = 40

# Codes of the model client (app.models.client) and what the person is shown.
FROM_MODEL = {
    "ASSIST-MODEL-UNREACHABLE": "ASSIST-MODEL-UNAVAILABLE",
    "ASSIST-MODEL-TIMEOUT": "ASSIST-MODEL-UNAVAILABLE",
    "ASSIST-MODEL-FAILED": "ASSIST-MODEL-UNAVAILABLE",
    "ASSIST-MODEL-RATE": "ASSIST-MODEL-UNAVAILABLE",
    "ASSIST-MODEL-BUDGET": "ASSIST-BUDGET-EXHAUSTED",
}
# No answer within the limit of a turn (M-03): the same message as no model.
TIMED_OUT = "ASSIST-MODEL-UNAVAILABLE"
STOPPED = "ASSIST-STOPPED"
# The remaining cases of F-ASS-06 (ASS-46-A3), sent by assist-core with their
# values or written by assist-api itself.
TURN_FAILED = "ASSIST-TURN-FAILED"
INTEGRATION_STOPPED = "ASSIST-INTEGRATION-STOPPED"
INTEGRATION_NOT_RELEASED = "ASSIST-INTEGRATION-NOT-RELEASED"
DELEGATION_EXPIRED = "ASSIST-DELEGATION-EXPIRED"
MAIL_NOT_SET_UP = "ASSIST-MAIL-NOT-SET-UP"
REMINDER_LIMIT = "ASSIST-REMINDER-LIMIT-REACHED"
TOPIC_BLOCKED = "ASSIST-MEMORY-TOPIC-BLOCKED"
# Codes of a send of assist-core and the message the window shows for each.
FROM_CORE = {
    **FROM_MODEL,
    **{
        code: code
        for code in (
            INTEGRATION_STOPPED,
            INTEGRATION_NOT_RELEASED,
            DELEGATION_EXPIRED,
            TOPIC_BLOCKED,
            TURN_FAILED,
        )
    },
}


class StatesError(ValueError):
    """A message file of the module does not hold to the rules of pattern 8."""


@dataclass(frozen=True)
class Message:
    """One message of pattern 8, ready to show."""

    code: str
    what: str
    consequence: str | None
    todo: str
    reference_label: str
    correlation_id: str
    note: str | None = None
    # The one next step as a button: its label and where it leads.
    action: tuple[str, str] | None = None


def _read(lang: str) -> Mapping[str, Any]:
    path = MESSAGES / f"codes.{lang}.yaml"
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or set(data) != {"version", "lang", "codes", "notes", "actions"}:
        raise StatesError(f"{path.name}: expected exactly version, lang, codes, notes and actions")
    if data["version"] != 1 or data["lang"] != lang:
        raise StatesError(f"{path.name}: expected version 1 and lang {lang}")
    return data


def _names(text: str) -> set[str]:
    return set(_NAMES.findall(text))


def _stand_in(entry: object) -> object:
    """The entry with the module's placeholders replaced, for the kit's check of pattern 8."""
    if not isinstance(entry, dict):
        return entry
    out = dict(entry)
    for part in ("what", "todo"):
        if isinstance(out.get(part), str):
            out[part] = _NAMES.sub(lambda m: _STAND_IN.get(m[1], m[0]), out[part])
    return out


def _check_code(lang: str, code: object, entry: object) -> dict[str, Any]:
    if not isinstance(code, str) or not is_well_formed_code(code) or not code.startswith("ASSIST-"):
        raise StatesError(f"codes.{lang}.yaml: {code!r} is no code of the module")
    try:
        check_code_text(_stand_in(entry), lang=lang)
    except Exception as exc:
        raise StatesError(f"codes.{lang}.yaml: {code}: {exc}") from exc
    assert isinstance(entry, dict)  # noqa: S101 - checked by the kit above
    names = _names(entry["what"]) | _names(entry["todo"])
    if unknown := names - {"contact", *VALUES}:
        raise StatesError(f"codes.{lang}.yaml: {code}: unknown placeholders {sorted(unknown)}")
    return {
        "what": entry["what"],
        "todo": entry["todo"],
        "consequence": entry.get("consequence"),
        "names": frozenset(names),
    }


def _check_action(lang: str, code: str, action: object) -> tuple[str, str]:
    if not isinstance(action, dict) or set(action) != {"label", "target"}:
        raise StatesError(f"codes.{lang}.yaml: action of {code} needs label and target")
    label, target = action["label"], action["target"]
    if target not in TARGETS:
        raise StatesError(f"codes.{lang}.yaml: action of {code}: unknown target {target!r}")
    if (
        not isinstance(label, str)
        or not 0 < len(label) <= MAX_LABEL
        or has_hidden_characters(label)
        or find_forbidden_patterns(label, "button")
    ):
        raise StatesError(f"codes.{lang}.yaml: action of {code}: no short label")
    return label, str(target)


@functools.cache
def _texts() -> Mapping[str, Mapping[str, Any]]:
    """Module codes per language, checked; German and English hold the same codes."""
    out: dict[str, dict[str, Any]] = {}
    for lang in LANGUAGES:
        data = _read(lang)
        codes, notes, actions = data["codes"], data["notes"], data["actions"]
        if not all(isinstance(x, dict) for x in (codes, notes, actions)):
            raise StatesError(f"codes.{lang}.yaml: codes, notes and actions are mappings")
        checked = {code: _check_code(lang, code, entry) for code, entry in codes.items()}
        for code, note in notes.items():
            if code not in checked:
                raise StatesError(f"codes.{lang}.yaml: note for unknown code {code}")
            if not isinstance(note, str) or not 0 < len(note) <= MAX_NOTE or _names(note):
                raise StatesError(f"codes.{lang}.yaml: note of {code} is no short text")
        for code in actions:
            if code not in checked:
                raise StatesError(f"codes.{lang}.yaml: action for unknown code {code}")
        buttons = {code: _check_action(lang, code, a) for code, a in actions.items()}
        for code, entry in checked.items():
            shown = [entry["what"], entry["todo"], *([notes[code]] if code in notes else [])]
            for text in shown:
                # Placeholders are filled from server-side values, so they are left out here.
                bare = _PLACEHOLDER.sub("", text)
                if has_hidden_characters(text) or find_forbidden_patterns(bare, "message"):
                    raise StatesError(f"codes.{lang}.yaml: {code}: forbidden pattern in {text!r}")
        out[lang] = {"codes": checked, "notes": dict(notes), "actions": buttons}
    de, en = out["de"], out["en"]
    if set(de["codes"]) != set(en["codes"]) or set(de["notes"]) != set(en["notes"]):
        raise StatesError("codes.de.yaml and codes.en.yaml hold different codes")
    if {c: a[1] for c, a in de["actions"].items()} != {c: a[1] for c, a in en["actions"].items()}:
        raise StatesError("codes.de.yaml and codes.en.yaml name different next steps")
    for code in de["codes"]:
        if de["codes"][code]["names"] != en["codes"][code]["names"]:
            raise StatesError(f"{code}: German and English take different placeholders")
    return out


def module_codes() -> frozenset[str]:
    return frozenset(_texts()["de"]["codes"])


def has_text(code: str, lang: str) -> bool:
    """Whether the module's catalogue of `lang` holds a text for `code`."""
    return lang in LANGUAGES and code in _texts()[lang]["codes"]


def placeholders(code: str) -> frozenset[str]:
    """The placeholders of a module code's texts ({contact} has a default)."""
    entry = _texts()["de"]["codes"].get(code)
    return frozenset(entry["names"]) if entry else frozenset()


def required(code: str) -> frozenset[str]:
    """The values a line of `code` must carry: its placeholders but {contact}."""
    return placeholders(code) & frozenset(VALUES)


def value_ok(name: str, value: object) -> bool:
    """A value of the module's placeholders: its shape, no hidden character, no code."""
    shape = VALUES.get(name)
    if shape is None or not isinstance(value, str) or not shape.fullmatch(value):
        return False
    if has_hidden_characters(value) or value != value.strip():
        return False
    # Markup is escaped in the window; codes, paths and technical words never get in.
    return not [h for h in find_forbidden_patterns(value, "message") if h.pattern != "markup"]


def check_values(code: str, params: Mapping[str, object] | None) -> dict[str, str]:
    """Exactly the values `code` takes, each in its shape; StatesError otherwise."""
    given = dict(params or {})
    if set(given) != required(code):
        raise StatesError(f"{code} takes the values {sorted(required(code))}")
    for name, value in given.items():
        if not value_ok(name, value):
            raise StatesError(f"{code}: the value of {name} does not fit")
    return {k: str(v) for k, v in given.items()}


def known(code: str) -> bool:
    """A code the conversation can show (module, kit, session expired)."""
    return code in module_codes() or code in KIT_CODES or code == SESSION_EXPIRED


def _contact(contact: str | None, lang: str) -> str:
    fallback: str = load_catalog().contact_default[lang]
    return contact.strip()[:120] if contact and contact.strip() else fallback


Links = Callable[[str], str | None]


def message(  # noqa: PLR0913 - a message with its values and the way to its next step
    code: str,
    lang: str,
    correlation_id: str,
    *,
    contact: str | None = None,
    params: Mapping[str, object] | None = None,
    links: Links | None = None,
) -> Message:
    """The three parts of `code` in `lang`; an unknown code shows the kit's generic text.

    A module code takes exactly the values of its placeholders (`params`);
    a missing or misshapen value raises StatesError. `links` resolves the
    target of the code's next step; without it, or without an address, the
    todo sentence is the next step alone.
    """
    lang = lang if lang in LANGUAGES else "en"
    cid = normalize_correlation_id(correlation_id)
    label = load_catalog().reference_label[lang]
    if code == SESSION_EXPIRED:
        what, kept, todo = _SENTENCE.split(
            kit_messages.text("states", lang, "session_expired.text")
        )
        return Message(code, what, kept, todo, label, cid)
    texts = _texts()[lang]
    entry = texts["codes"].get(code)
    if entry is None:
        shown = display_text(
            code if code in KIT_CODES else "PK-INTERNAL-001",
            correlation_id=cid,
            lang=lang,
            params={"contact": _contact(contact, lang)},
        )
        return Message(shown.code, shown.what, shown.consequence, shown.todo, label, cid)
    values = {"contact": _contact(contact, lang), **check_values(code, params)}

    def fill(text: str) -> str:
        # One pass over the template: an inserted value is never expanded again.
        return _NAMES.sub(lambda m: values[m[1]], text)

    consequence = consequence_text(lang, entry["consequence"], {}) if entry["consequence"] else None
    action = None
    if code in texts["actions"] and links is not None:
        button, target = texts["actions"][code]
        href = links(target)
        action = (button, href) if href else None
    return Message(
        code,
        fill(entry["what"]),
        consequence,
        fill(entry["todo"]),
        label,
        cid,
        texts["notes"].get(code),
        action,
    )


def plain(code: str, lang: str, params: Mapping[str, object] | None = None) -> str:
    """The message of a module code as one plain text, for a channel without pattern 8."""
    m = message(code, lang, "-", params=params)
    return " ".join(p for p in (m.what, m.consequence, m.todo) if p)


def line_body(code: str, correlation_id: str, params: Mapping[str, object] | None = None) -> str:
    """What a line of the conversation keeps of an error: code, correlation id and values."""
    if not known(code):
        raise StatesError(f"unknown code {code}")
    values = check_values(code, params) if code in module_codes() else {}
    if params and not values:
        raise StatesError(f"{code} takes no values")
    body = f"{code} {normalize_correlation_id(correlation_id)}"
    return f"{body} {urlencode(sorted(values.items()))}" if values else body


def parse_line(body: str) -> tuple[str, str, dict[str, str]] | None:
    """Code, correlation id and values of an error line; None for anything else."""
    code, _, rest = body.partition(" ")
    cid, _, raw = rest.partition(" ")
    if not known(code) or not cid:
        return None
    try:
        values = dict(parse_qsl(raw, keep_blank_values=True, strict_parsing=bool(raw)))
        values = check_values(code, values) if code in module_codes() else {}
    except (StatesError, ValueError):
        return None
    if raw and not values:
        return None
    return code, normalize_correlation_id(cid), values
