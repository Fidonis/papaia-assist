"""The language catalogues are complete in German and English (ASS-44-A4, NF-11).

`scripts/check_catalog.py` (part of `make lint`, so of the CI job `lint`)
collects every text the assistant shows: the page texts of the templates,
the texts the code passes to `translate`, and the messages of pattern 8. Each
must have its German entry; the messages files of both languages name the
same codes with every part filled. A text that is added in English only, or
a message that exists in one language only, fails the check.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import ModuleType

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "check_catalog.py"


def _script() -> ModuleType:
    spec = importlib.util.spec_from_file_location("check_catalog", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["check_catalog"] = module
    spec.loader.exec_module(module)
    return module


@pytest.mark.req("AR-15", "NF-11")
def test_the_catalogues_of_the_repository_are_complete() -> None:
    check = _script()
    assert check.problems(ROOT) == []
    # The check sees the texts of the code as well, not only the templates.
    texts = check.code_texts(ROOT / "src" / "app")
    assert "You have no reminders planned." in " ".join(texts)
    assert "1 unread delivery" in texts
    assert len(check.page_texts(ROOT / "src" / "app" / "templates")) > 100


@pytest.mark.req("AR-15", "NF-11")
def test_a_text_in_english_only_fails(tmp_path: Path) -> None:
    check = _script()
    src = tmp_path / "src" / "app"
    (src / "templates").mkdir(parents=True)
    (src / "templates" / "x.html").write_text('<p>{{ _("Known") }} {{ _("Only English") }}</p>')
    (src / "core.py").write_text(
        'NOTE = "Also only English"\n\ndef f(lang):\n    return translate(NOTE, lang)\n'
    )
    found = check.missing({"Known": "Bekannt"}, src)
    assert found == ["Also only English", "Only English"]


@pytest.mark.req("AR-15", "NF-11")
def test_a_message_in_one_language_only_or_with_an_empty_part_fails() -> None:
    check = _script()
    de = {"A": {"what": "Etwas.", "todo": "Tun."}, "B": {"what": "Etwas.", "todo": ""}}
    en = {"A": {"what": "Something.", "todo": "Do."}, "C": {"what": "x", "todo": "y"}}
    assert check.message_gaps(de, en) == [
        "B: de todo is empty",
        "B: missing in en",
        "C: missing in de",
    ]
