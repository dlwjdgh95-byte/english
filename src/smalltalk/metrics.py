"""세션 지표 계산 (보고서 5장). 분모는 모두 학습자의 발화 시간(분)이다."""

from __future__ import annotations

from dataclasses import asdict, dataclass

from .config import MetricsConfig
from .models import Pause, StuckEvent, Utterance
from .pauses import turn_spans
from .syllables import count_syllables
from .text import has_hangul, is_filler


@dataclass
class Metrics:
    speaking_time_s: float
    words: int
    syllables: int
    pruned_syllables: int
    speech_rate_spm: float | None  # 막힘 부분을 뺀 음절 수 기준 (주 지표)
    speech_rate_unpruned_spm: float | None
    mid_clause_pause_per_min: float | None  # 주 지표
    pause_per_min: float | None
    mean_pause_s: float | None
    repetition_per_min: float | None
    self_correction_per_min: float | None
    filler_per_min: float | None
    stuck_utterances_per_10min: float | None
    reuse_rate: float | None
    low_data: bool

    def to_dict(self) -> dict:
        return asdict(self)


def _rate(n: float, minutes: float, digits: int = 2) -> float | None:
    return None if minutes <= 0 else round(n / minutes, digits)


def compute_metrics(utts: list[Utterance], pauses: list[Pause],
                    events: list[StuckEvent], duration_s: float,
                    cfg: MetricsConfig) -> Metrics:
    learner = [u for u in utts if u.speaker == "learner"]
    all_words = {}
    for u in learner:
        for i, w in enumerate(u.words):
            all_words[u.word_start + i] = w
    speaking = 0.0
    for s, e in turn_spans(learner):
        speaking += all_words[e - 1].e - all_words[s].s
    minutes = speaking / 60.0

    pruned_idx: set[int] = set()
    start_of = {u.idx: u.word_start for u in learner}
    for ev in events:
        if ev.utterance_idx in start_of:
            for k in ev.evidence.get("pruned", []):
                pruned_idx.add(start_of[ev.utterance_idx] + k)

    syl = 0
    pruned_syl = 0
    fillers = 0
    words = 0
    for k, w in all_words.items():
        n = count_syllables(w.w)
        syl += n
        if is_filler(w.w):
            fillers += 1
            continue
        words += 1
        if k in pruned_idx or has_hangul(w.w):
            continue
        pruned_syl += n

    learner_pauses = [p for p in pauses if p.after_word in all_words]
    mid = sum(1 for p in learner_pauses if p.mid_clause)
    count = lambda t: sum(1 for e in events if e.type == t)  # noqa: E731
    stuck_utts = len({e.utterance_idx for e in events})
    return Metrics(
        speaking_time_s=round(speaking, 2),
        words=words,
        syllables=syl,
        pruned_syllables=pruned_syl,
        speech_rate_spm=_rate(pruned_syl, minutes, 1),
        speech_rate_unpruned_spm=_rate(syl, minutes, 1),
        mid_clause_pause_per_min=_rate(mid, minutes),
        pause_per_min=_rate(len(learner_pauses), minutes),
        mean_pause_s=(round(sum(p.duration_s for p in learner_pauses) / len(learner_pauses), 3)
                      if learner_pauses else None),
        repetition_per_min=_rate(count("repetition"), minutes),
        self_correction_per_min=_rate(count("self_correction"), minutes),
        filler_per_min=_rate(fillers, minutes),
        stuck_utterances_per_10min=(round(stuck_utts / (duration_s / 600.0), 2)
                                    if duration_s > 0 else None),
        reuse_rate=None,
        low_data=speaking < cfg.low_data_speaking_s,
    )
