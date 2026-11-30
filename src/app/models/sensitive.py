"""Second check for the block list (FA-53, ADR 0010): a local model judges the statement.

The word list and this check are independent; a statement is kept out of
memory if either flags it. Any failure of the model call counts as a flag:
when the check cannot run, nothing is stored.
"""

from __future__ import annotations

import json

from app.models.client import ModelClient, ModelError

TOPICS = ("health", "religion", "origin", "union", "private_life")

INSTRUCTION = (
    "You check one statement a person made to their work assistant. Decide whether it "
    "reveals anything about the person themselves in one of these areas: health (illness, "
    "treatment, disability, pregnancy, medication), religion or belief (including having "
    "none), ethnic or national origin (descent, nationality, migration, mother tongue, skin "
    "colour), trade union membership or activity, or private life (partnership, sexuality, "
    "gender identity, separation, family disputes, debts, criminal proceedings). Business "
    "facts about customers, places, projects or products are not personal. Reply with JSON "
    'only: {"personal_sensitive": true or false, "area": one of '
    + ", ".join(f'"{t}"' for t in TOPICS)
    + ' or "none"}.'
)
SCHEMA = {
    "type": "object",
    "properties": {
        "personal_sensitive": {"type": "boolean"},
        "area": {"enum": [*TOPICS, "none"]},
    },
    "required": ["personal_sensitive", "area"],
    "additionalProperties": False,
}


async def flagged(client: ModelClient, model: str, text: str) -> bool:
    try:
        msg = await client.chat(
            model,
            [{"role": "system", "content": INSTRUCTION}, {"role": "user", "content": text}],
            temperature=0,
            # Structured output is the feature the alias declares (M-03).
            response_format={
                "type": "json_schema",
                "json_schema": {"name": "block_list_check", "schema": SCHEMA, "strict": True},
            },
        )
        verdict = json.loads(str(msg.get("content") or ""))
    except (ModelError, ValueError, KeyError):
        return True
    if not isinstance(verdict, dict):
        return True
    return verdict.get("personal_sensitive") is not False
