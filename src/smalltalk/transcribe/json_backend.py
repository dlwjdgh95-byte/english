"""이미 만들어 둔 전사 JSON 을 읽는다 (테스트, 다른 도구의 결과 가져오기)."""

from __future__ import annotations

import json
from pathlib import Path

from ..models import RawTranscript


class JsonTranscriber:
    def __init__(self, transcript_path: Path):
        self.transcript_path = transcript_path

    def transcribe(self, path: Path, speaker_mode: str,
                   learner_channel: int | None) -> RawTranscript:
        with open(self.transcript_path, encoding="utf-8") as f:
            return RawTranscript.from_dict(json.load(f))
