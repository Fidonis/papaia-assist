"""Completeness of the language catalogues in German and English (ASS-44-A4, NF-11).

English is the source language: every text the assistant shows is written in
English in the code or a template and translated by the German gettext
catalogue `src/app/locale/de/LC_MESSAGES/messages.po`. This check collects

* the page texts of the templates (`_("...")`),
* the texts the code passes to `translate(...)`, `tr(...)` or `_(...)`: a
  string literal, or a module constant in capitals (a string, or a tuple,
  list or mapping of strings, also by subscript or attribute), resolved over
  every module of `src/app`,
* the error catalogue of the API (`app.errors.CATALOG`),

and fails for each one without a German entry, for an entry of the
catalogue that is empty or marked fuzzy, and for a message of pattern 8
(`src/app/messages/codes.<lang>.yaml`) that exists in one language only or
has an empty part. Arguments that are no constant (a variable that holds a
text built elsewhere) are not followed; their sources are constants of their
own and are found there.

Usage: uv run python scripts/check_catalog.py
"""

from __future__ import annotations

import ast
import re
import sys
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

import yaml
from babel.messages.pofile import read_po

ROOT = Path(__file__).resolve().parents[1]
CALLS = frozenset({"translate", "tr", "_"})
_CONSTANT = re.compile(r"_?[A-Z][A-Z0-9_]*")
_PAGE_TEXT = re.compile(r'_\("((?:[^"\\]|\\.)*)"\)')


def _strings(node: ast.AST, constants: Mapping[str, set[str]]) -> set[str]:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return {node.value}
    if isinstance(node, ast.Tuple | ast.List | ast.Set):
        return {s for e in node.elts for s in _strings(e, constants)}
    if isinstance(node, ast.Dict):
        return {s for v in node.values for s in _strings(v, constants)}
    if isinstance(node, ast.IfExp):
        return _strings(node.body, constants) | _strings(node.orelse, constants)
    if isinstance(node, ast.Subscript):
        return _strings(node.value, constants)
    if isinstance(node, ast.Name) and _CONSTANT.fullmatch(node.id):
        return set(constants.get(node.id, ()))
    if isinstance(node, ast.Attribute) and _CONSTANT.fullmatch(node.attr):
        return set(constants.get(node.attr, ()))
    return set()


def _constants(trees: Iterable[ast.Module]) -> dict[str, set[str]]:
    """Module constants in capitals and the strings they hold, over every module."""
    out: dict[str, set[str]] = {}
    trees = list(trees)
    # Twice, so a constant made of another module's constant is resolved as well.
    for _ in range(2):
        for tree in trees:
            for node in tree.body:
                if isinstance(node, ast.Assign):
                    targets, value = node.targets, node.value
                elif isinstance(node, ast.AnnAssign) and node.value is not None:
                    targets, value = [node.target], node.value
                else:
                    continue
                for target in targets:
                    if isinstance(target, ast.Name) and _CONSTANT.fullmatch(target.id):
                        found = _strings(value, out)
                        if found:
                            out.setdefault(target.id, set()).update(found)
    return out


def code_texts(src: Path) -> set[str]:
    """Every text the code under `src` hands to the translation."""
    trees = [ast.parse(p.read_text(encoding="utf-8")) for p in sorted(src.rglob("*.py"))]
    constants = _constants(trees)
    out: set[str] = set()
    for tree in trees:
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call) or not node.args:
                continue
            func = node.func
            name = (
                func.id
                if isinstance(func, ast.Name)
                else func.attr
                if isinstance(func, ast.Attribute)
                else ""
            )
            if name in CALLS:
                out |= _strings(node.args[0], constants)
    return {t for t in out if t.strip()}


def page_texts(templates: Path) -> set[str]:
    out: set[str] = set()
    for path in sorted(templates.rglob("*.html")):
        out |= set(_PAGE_TEXT.findall(path.read_text(encoding="utf-8")))
    return out


def missing(german: Mapping[str, str], src: Path) -> list[str]:
    """Texts of the templates and the code under `src` without a German entry."""
    texts = page_texts(src / "templates") | code_texts(src)
    return sorted(t for t in texts if not german.get(t))


def _catalogue(po: Path) -> tuple[dict[str, str], list[str]]:
    with po.open("rb") as f:
        catalog = read_po(f, locale="de")
    entries: dict[str, str] = {}
    problems: list[str] = []
    for message in catalog:
        if not message.id:
            continue
        msgid, msgstr = str(message.id), str(message.string)
        entries[msgid] = msgstr
        if not msgstr.strip():
            problems.append(f"catalogue: empty German entry for {msgid!r}")
        if message.fuzzy:
            problems.append(f"catalogue: fuzzy German entry for {msgid!r}")
    return entries, problems


def message_gaps(
    de: Mapping[str, Mapping[str, Any]], en: Mapping[str, Mapping[str, Any]]
) -> list[str]:
    """Messages of pattern 8 in one language only, or with an empty part."""
    out: list[str] = []
    for code in sorted(set(de) | set(en)):
        for lang, own, other, other_lang in (("de", de, en, "en"), ("en", en, de, "de")):
            if code not in own:
                continue
            for part, text in own[code].items():
                if not str(text or "").strip():
                    out.append(f"{code}: {lang} {part} is empty")
            if code not in other:
                out.append(f"{code}: missing in {other_lang}")
    return sorted(set(out))


def _messages(root: Path, lang: str) -> dict[str, dict[str, Any]]:
    path = root / "src" / "app" / "messages" / f"codes.{lang}.yaml"
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    out: dict[str, dict[str, Any]] = {code: dict(entry) for code, entry in data["codes"].items()}
    for code, note in (data.get("notes") or {}).items():
        out.setdefault(f"{code} (note)", {})["note"] = note
    return out


def problems(root: Path = ROOT) -> list[str]:
    src = root / "src" / "app"
    german, out = _catalogue(src / "locale" / "de" / "LC_MESSAGES" / "messages.po")
    out += [f"no German entry: {text!r}" for text in missing(german, src)]
    sys.path.insert(0, str(root / "src"))
    from app.errors import CATALOG  # noqa: PLC0415

    out += [
        f"no German entry for {code}: {t!r}" for code, t in CATALOG.items() if not german.get(t)
    ]
    out += [
        f"messages: {gap}" for gap in message_gaps(_messages(root, "de"), _messages(root, "en"))
    ]
    return out


def main() -> int:
    found = problems()
    for problem in found:
        print(f"check-catalog: {problem}", file=sys.stderr)
    if found:
        return 1
    print("check-catalog: German and English complete")
    return 0


if __name__ == "__main__":
    sys.exit(main())
