"""A blocked entry shows in My area why it is no longer used (ASS-07-A1, F-ASS-08).

The item of the collection `memory_entries` carries the status: in use, or
not used any more because the person may no longer see the source. A blocked
entry can only be deleted.
"""

from __future__ import annotations

import dataclasses
from pathlib import Path

import pytest
import yaml

from app.api.me_v2 import item_of
from app.core.content import DataClass
from app.core.memory import BLOCKED, SOURCE, MemoryEntry, SourceRef

AT = 1_800_000_000
MANIFEST = Path(__file__).resolve().parents[2] / "deploy/papaia-addon/papaia-app.yaml"
ENTRY = MemoryEntry(
    owner="anna",
    content="MARKE-G-DA Frist ist der 3.12.",
    kind="fact",
    origin_room="web:anna",
    origin_message="k1",
    origin_at=AT,
    label=SOURCE,
    confirmed=True,
    expires_at=AT + 86_400,
    derived=False,
    source_refs=(SourceRef("docs-archive", "document", "d-a", DataClass.CONFIDENTIAL),),
    data_class=DataClass.CONFIDENTIAL,
    created_at=AT,
)


@pytest.mark.req("FA-52", "FA-54")
def test_a_blocked_entry_is_shown_as_no_longer_used_and_can_only_be_deleted() -> None:
    active = item_of(7, ENTRY)
    assert (active["state"], active["fields"]["status"]) == ("active", "aktiv")
    assert active["operations"] == ["update", "delete"]
    blocked = item_of(7, dataclasses.replace(ENTRY, state=BLOCKED))
    assert (blocked["state"], blocked["fields"]["status"]) == ("ended", "gesperrt")
    assert blocked["operations"] == ["delete"]
    assert blocked["etag"] != active["etag"]


@pytest.mark.req("FA-52")
def test_the_declaration_names_the_status_with_the_sentence_of_the_blocked_label() -> None:
    doc = yaml.safe_load(MANIFEST.read_text(encoding="utf-8"))
    [memory] = [g for g in doc["personal_settings"]["groups"] if g["id"] == "memory_entries"]
    [status] = [f for f in memory["item"]["fields"] if f["key"] == "status"]
    assert status["editable"] is False and status["type"] == "choice"
    titles = {o["value"]: o["title"]["de"] for o in status["options"]}
    assert titles == {
        "aktiv": "Wird verwendet",
        "gesperrt": "Wird nicht mehr verwendet, weil Sie die Quelle nicht mehr sehen dürfen.",
    }
