"""The platform's word check over the assistant's texts (ASS-44-A3, ADR 0045).

Runs `papaia_kit.ui.words.check_module` over the export of the page texts
(`i18n/export`, current per `scripts/export_texts.py --check`), the templates
and the module's message files. Findings that are known and reviewed stand in
`i18n/words-known.yaml`, each group with its reason and the ticket that removes
it. The check fails on a finding that is not listed and on a listed finding
that no longer occurs, so the list only ever shrinks.

    python scripts/check_words.py
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

import yaml
from papaia_kit.ui.words import WordFinding, check_module

ROOT = Path(__file__).resolve().parents[1]
KNOWN = ROOT / "i18n" / "words-known.yaml"
TICKET = re.compile(r"ASSIST-\d{3}")


def finding_id(f: WordFinding) -> str:
    return f"{f.check} {f.location} {f.match}"


def known() -> set[str]:
    data = yaml.safe_load(KNOWN.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or set(data) != {"version", "groups"} or data["version"] != 1:
        raise SystemExit("words-known.yaml: expected version 1 and groups")
    out: set[str] = set()
    for group in data["groups"]:
        if not isinstance(group, dict) or set(group) != {"ticket", "reason", "findings"}:
            raise SystemExit("words-known.yaml: a group has exactly ticket, reason, findings")
        if not TICKET.fullmatch(str(group["ticket"])) or not str(group["reason"]).strip():
            raise SystemExit(f"words-known.yaml: group without ticket or reason: {group}")
        for item in group["findings"]:
            if item in out:
                raise SystemExit(f"words-known.yaml: listed twice: {item}")
            out.add(str(item))
    return out


def main() -> int:
    findings = [f for f in check_module(ROOT) if f.severity == "error"]
    found = {finding_id(f) for f in findings}
    listed = known()
    new = sorted(found - listed)
    stale = sorted(listed - found)
    for f in findings:
        if finding_id(f) in new:
            print(f"check_words: {f.check} {f.location}: {f.message}")
    for item in stale:
        print(f"check_words: listed but no longer found, remove it: {item}")
    if new or stale:
        return 1
    print(f"check_words: no new finding ({len(found)} known, see i18n/words-known.yaml)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
