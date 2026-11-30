"""Export of the page texts for the platform's word check (ASS-44-A3, ADR 0045).

The kit's word check (`papaia_kit.ui.words`) reads every text of the user
interface as `i18n/export/<lang>.json`: entries `{key, text, kind}`. English is
the source language of the catalogue, German comes from
`src/app/locale/de/LC_MESSAGES/messages.po`. A text gets its kind from where it
is used: page titles and the navigation's rows (`app.shell`) are `title` and
`nav`, catalogue entries that carry an error code are `message`, every other
entry is `text`. Keys are stable: named for titles and rows, else derived from
the English text.

    python scripts/export_texts.py            write the export
    python scripts/export_texts.py --check    fail when the export is not current
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

from babel.messages.pofile import read_po

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from app import shell  # noqa: E402

PO = ROOT / "src" / "app" / "locale" / "de" / "LC_MESSAGES" / "messages.po"
EXPORT = ROOT / "i18n" / "export"


def named() -> dict[str, tuple[str, str]]:
    """English text -> (key, kind) for the titles and rows of the frame."""
    out: dict[str, tuple[str, str]] = {"Overview": ("title.home", "title")}
    for key, text in shell.TITLES.items():
        out[text] = (f"title.{key}", "title")
    for key, text in shell.NAV_LABELS.items():
        out[text] = (f"nav.{key}", "nav")
    for text, target in shell.ME_ROWS:
        out[text] = (f"nav.me.{target}", "nav")
    return out


def key_of(text: str) -> str:
    return "text." + hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def build() -> dict[str, list[dict[str, str]]]:
    with PO.open("rb") as f:
        catalog = read_po(f, locale="de")
    names = named()
    out: dict[str, list[dict[str, str]]] = {"de": [], "en": []}
    for m in catalog:
        if not m.id or not isinstance(m.id, str):
            continue
        coded = any(c.startswith("ASSIST-") for c in m.auto_comments)
        key, kind = names.get(m.id, (key_of(m.id), "message" if coded else "text"))
        out["en"].append({"key": key, "text": m.id, "kind": kind})
        out["de"].append({"key": key, "text": str(m.string), "kind": kind})
    for entries in out.values():
        entries.sort(key=lambda e: e["key"])
    return out


def render(entries: list[dict[str, str]]) -> str:
    return json.dumps(entries, ensure_ascii=False, indent=1) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--check", action="store_true", help="fail when the export is stale")
    args = parser.parse_args(argv)
    stale = []
    for lang, entries in build().items():
        path = EXPORT / f"{lang}.json"
        text = render(entries)
        if args.check:
            if not path.is_file() or path.read_text(encoding="utf-8") != text:
                stale.append(path.relative_to(ROOT).as_posix())
            continue
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    if stale:
        print(f"export_texts: not current: {', '.join(stale)} (run scripts/export_texts.py)")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
