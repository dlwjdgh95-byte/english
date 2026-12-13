"""분석 파이프라인이 주고받는 데이터 구조."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass
class Word:
    w: str  # 전사된 단어(앞뒤 구두점 포함)
    s: float  # 시작 초
    e: float  # 끝 초
    p: float = 1.0  # 전사 확률


@dataclass
class Region:
    s: float
    e: float


@dataclass
class LanguageSpan:
    s: float
    e: float
    ko: float
    en: float
    ko_text: str | None = None


@dataclass
class RawTranscript:
    """전사 결과 원본. 임계값을 바꿔 다시 분석할 때 이것만 있으면 된다."""

    words: list[Word]
    duration_s: float
    speech_regions: list[Region] | None = None
    partner_regions: list[Region] | None = None
    language_spans: list[LanguageSpan] = field(default_factory=list)
    backend: str = "json"
    model: str = "unknown"
    settings: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "RawTranscript":
        def regions(key: str) -> list[Region] | None:
            v = d.get(key)
            return None if v is None else [Region(**r) for r in v]

        return cls(
            words=[Word(**w) for w in d["words"]],
            duration_s=float(d["duration_s"]),
            speech_regions=regions("speech_regions"),
            partner_regions=regions("partner_regions"),
            language_spans=[LanguageSpan(**x) for x in d.get("language_spans", [])],
            backend=d.get("backend", "json"),
            model=d.get("model", "unknown"),
            settings=d.get("settings", {}),
        )


@dataclass
class Utterance:
    idx: int
    turn_idx: int
    word_start: int  # 전체 단어 목록에서의 시작 인덱스(포함)
    word_end: int  # 끝 인덱스(제외)
    words: list[Word]
    speaker: str = "learner"
    speaker_source: str = "single_track"

    @property
    def start_s(self) -> float:
        return self.words[0].s

    @property
    def end_s(self) -> float:
        return self.words[-1].e

    @property
    def text(self) -> str:
        return " ".join(w.w for w in self.words)


@dataclass
class Pause:
    after_word: int  # 전체 단어 인덱스. 이 단어 뒤에 휴지가 있다.
    start_s: float
    end_s: float
    duration_s: float
    mid_clause: bool
    within_utterance: bool


@dataclass
class StuckEvent:
    type: str
    utterance_idx: int
    start_s: float
    end_s: float
    word_start: int | None  # 발화 안에서의 단어 인덱스
    word_end: int | None
    severity: float
    confidence: float
    evidence: dict[str, Any] = field(default_factory=dict)
