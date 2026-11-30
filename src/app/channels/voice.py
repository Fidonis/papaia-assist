"""Voice messages (FA-80), only with the `voice` profile of the core.

The audio goes to a temporary file in a private work directory, is
transcribed locally (route `voice-stt` of the profile) and is removed
afterwards, also when transcription fails. The transcript counts as text of
the same person in the same channel; a forwarded voice message is foreign
content. Without the profile the assistant answers with a fixed notice.
"""

from __future__ import annotations

import tempfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path


class VoiceOff(RuntimeError):  # noqa: N818 - a state, not a failure of the caller
    code = "ASSIST-VOICE-OFF"


@dataclass(frozen=True)
class Transcript:
    text: str
    sender: str
    foreign: bool


@dataclass
class VoiceInput:
    transcribe: Callable[[Path], str] | None
    workdir: Path

    def handle(self, audio: bytes, *, sender: str, forwarded: bool) -> Transcript:
        if self.transcribe is None:
            raise VoiceOff("the voice profile is not active")
        fd, name = tempfile.mkstemp(dir=self.workdir, suffix=".audio")
        path = Path(name)
        try:
            with open(fd, "wb") as f:
                f.write(audio)
            text = self.transcribe(path)
        finally:
            path.unlink(missing_ok=True)
        return Transcript(text.strip(), sender, foreign=forwarded)
