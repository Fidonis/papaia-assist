"""Introduction on joining and the fixed commands (FA-03, FA-05).

Texts come from the catalogue; English is the source language.
"""

from __future__ import annotations

import re

from app.channels.addressing import Addressing
from app.core import triggers
from app.i18n.catalog import translate

COMMANDS = ("help", "mute", "unmute", "forget", "who")
_WORDS = {
    "help": ("hilfe", "help"),
    "mute": ("stumm", "mute"),
    "unmute": ("sprich wieder", "unmute"),
    "forget": ("vergiss das", "forget that", "forget this"),
    "who": ("wer bist du", "who are you"),
}
_READS = {
    "addressed": "I only read messages in which I am addressed.",
    "attentive": "I also read messages of persons who switched on the attentive mode.",
}


def introduction(name: str, lang: str, *, reads: str) -> str:
    head = translate("I am {name}, an AI assistant.", lang).format(name=name)
    how = translate(_READS[reads], lang)
    mute = translate('Write "{name}, mute" to silence me in this room.', lang).format(name=name)
    return f"{head} {how} {mute}"


def remember_of(text: str, addressing: Addressing) -> str | None:
    """The statement after a fixed phrase of remembering (FA-51; list in `channels/triggers`)."""
    wish = triggers.recognise(addressing.strip(text).strip())
    if wish is None or wish.kind != "merken" or not wish.text:
        return None
    return wish.text


def command_of(text: str, addressing: Addressing) -> str | None:
    rest = addressing.strip(text).strip().rstrip("?!.").strip().lower()
    for cmd, words in _WORDS.items():
        if any(re.fullmatch(re.escape(w), rest) for w in words):
            return cmd
    return None
