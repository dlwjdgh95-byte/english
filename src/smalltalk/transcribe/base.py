from __future__ import annotations

from pathlib import Path
from typing import Protocol

from ..models import RawTranscript


class Transcriber(Protocol):
    def transcribe(self, path: Path, speaker_mode: str,
                   learner_channel: int | None) -> RawTranscript: ...
