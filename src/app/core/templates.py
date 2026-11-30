"""Mandate templates for typical roles (FA-72).

A template is a mandate with `$` placeholders. Filling it in yields a mandate
proposal; it still needs the second person's approval like any other change.
"""

from __future__ import annotations

from importlib import resources
from string import Template

TEMPLATES = ("personal", "function-mailbox", "team", "strict-local")


def render(template: str, **values: str) -> str:
    if template not in TEMPLATES:
        raise KeyError(template)
    text = (resources.files("app.core") / "mandate_templates" / f"{template}.yaml").read_text(
        encoding="utf-8"
    )
    return Template(text).substitute(values)
