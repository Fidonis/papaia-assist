"""Building blocks (SE-27): approved texts that may go out without approval.

Only code fills values, only into fixed fields of a known kind. The rules
of the mail sink in Flow apply: reply only to the sender, whose domain is
allowed and carries dmarc=pass; content at most public; a daily limit.
"""

from __future__ import annotations

import re
import string
from dataclasses import dataclass

FIELD_KINDS = {
    "date": re.compile(r"\d{1,2}\.\d{1,2}\.(\d{2}|\d{4})?"),
    "time": re.compile(r"\d{1,2}:\d{2}"),
    "case": re.compile(r"[A-Z0-9][A-Z0-9-]{0,19}"),
    "weekday": re.compile(r"(Mo|Di|Mi|Do|Fr|Sa|So)[a-z]{0,8}"),
}


class BlockError(ValueError):
    def __init__(self, message: str, code: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class Block:
    id: str
    text: str
    fields: tuple[str, ...]
    approved_by: str | None
    max_per_day: int


@dataclass(frozen=True)
class BlockMail:
    to: str
    text: str
    block: str


def _placeholders(text: str) -> set[str]:
    return {f for _, f, _, _ in string.Formatter().parse(text) if f is not None}


def render_block(
    block: Block,
    values: dict[str, str],
    *,
    reply_to: str,
    sender: str,
    sender_dmarc_pass: bool,
    allowed_domains: frozenset[str],
    sent_today: int,
) -> BlockMail:
    if block.approved_by is None:
        raise BlockError("the block is not approved", "ASSIST-BLOCK-UNAPPROVED")
    if (
        set(block.fields) != _placeholders(block.text)
        or set(values) != set(block.fields)
        or not set(block.fields) <= set(FIELD_KINDS)
    ):
        raise BlockError("only the fixed fields can be filled", "ASSIST-BLOCK-FIELD")
    for name, value in values.items():
        if not FIELD_KINDS[name].fullmatch(value):
            raise BlockError(f"value for {name} is not of its kind", "ASSIST-BLOCK-VALUE")
    domain = sender.rpartition("@")[2].lower()
    if reply_to.lower() != sender.lower() or domain not in allowed_domains or not sender_dmarc_pass:
        raise BlockError("a block answers only the checked sender", "ASSIST-BLOCK-RECIPIENT")
    if sent_today >= block.max_per_day:
        raise BlockError("the daily limit of the block is reached", "ASSIST-BLOCK-RATE")
    return BlockMail(sender, block.text.format(**values), block.id)
