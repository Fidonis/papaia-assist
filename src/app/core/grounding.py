"""Times and numbers in an answer that no source supports (FA-60, SE-50).

A small local model sometimes adds details, such as a time that no mail
named. Without a model, this finds clock times and numbers of three or more
digits in the answer that appear neither in what the turn read nor in the
person's message. The turn names them in a note; it does not change the
answer, so nothing true is lost.
"""

from __future__ import annotations

import re
from collections.abc import Iterable

_TIME = re.compile(r"\b(?:[01]?\d|2[0-3])[:.][0-5]\d\b")
_NUMBER = re.compile(r"\b\d{1,3}(?:[.,]\d{3})+\b|\b\d{3,}\b")


def _digits(token: str) -> str:
    return re.sub(r"\D", "", token).lstrip("0") or "0"


def _tokens(text: str) -> list[str]:
    found = [(m.start(), m.group()) for p in (_TIME, _NUMBER) for m in p.finditer(text)]
    return [t for _, t in sorted(found)]


def unsupported(
    answer: str, sources: Iterable[str], *, given: Iterable[str] = ()
) -> tuple[str, ...]:
    known = set()
    for text in (*sources, *given):
        known |= {_digits(t) for t in _tokens(text)}
        known |= {_digits(t) for t in re.findall(r"\d+", text)}
    out: list[str] = []
    for token in _tokens(answer):
        if _digits(token) not in known and token not in out:
            out.append(token)
    return tuple(out)
