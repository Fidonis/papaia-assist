"""Is the assistant addressed? Decided by code, never by a model (FA-01).

Addressed means: the channel reports a mention of the assistant, the message
replies to one of its messages, or one of its names stands as the salutation
at the start (optionally after a greeting or an @). A name elsewhere in the
sentence ("Wir sollten Vera fragen") is not an address.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from app.channels.contract import ChannelEvent

_GREETING = r"(?:(?:hallo|hi|hey|servus|moin|guten\s+(?:morgen|tag|abend)|liebe[rs]?|hello)\s+)?"


@dataclass(frozen=True)
class Addressing:
    own_id: str
    names: tuple[str, ...]
    _pattern: re.Pattern[str] = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        alts = "|".join(re.escape(n) for n in sorted(self.names, key=len, reverse=True))
        pattern = rf"^\s*{_GREETING}@?(?:{alts})(?![\wäöüß])\s*(?:[,:!?.]|$|\s+\S)"
        object.__setattr__(self, "_pattern", re.compile(pattern, re.IGNORECASE))

    def addressed(self, e: ChannelEvent) -> bool:
        if e.direct or self.own_id in e.mentions or e.reply_to_own:
            return True
        return bool(self._pattern.match(e.text))

    def strip(self, text: str) -> str:
        m = self._pattern.match(text)
        return text[m.end() - 1 :].lstrip(" ,:!?.") if m else text
