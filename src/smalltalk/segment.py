"""차례(turn)와 문장 단위 발화(utterance) 나누기."""

from __future__ import annotations

from .config import SegmentConfig
from .models import RawTranscript, Region, Utterance
from .text import ends_sentence


def _overlap(a_s: float, a_e: float, regions: list[Region]) -> float:
    return sum(max(0.0, min(a_e, r.e) - max(a_s, r.s)) for r in regions)


def turn_breaks(raw: RawTranscript, mode: str, cfg: SegmentConfig,
                monologue: bool = False) -> set[int]:
    """i 번째 단어 앞에서 차례가 바뀌면 i 를 담는다.

    monologue(측정용 독백)는 상대 차례가 없으므로 긴 침묵도 차례 경계가 아니다.
    """
    breaks: set[int] = set()
    if monologue and mode != "stereo":
        return breaks
    words = raw.words
    for i in range(1, len(words)):
        gap_s, gap_e = words[i - 1].e, words[i].s
        gap = gap_e - gap_s
        if mode == "stereo":
            partner = _overlap(gap_s, gap_e, raw.partner_regions or [])
            if partner >= cfg.partner_min_speech_s or gap >= cfg.stereo_max_gap_s:
                breaks.add(i)
        elif gap >= cfg.turn_gap_s:
            breaks.add(i)
    return breaks


def segment(raw: RawTranscript, mode: str, cfg: SegmentConfig,
            monologue: bool = False) -> list[Utterance]:
    words = raw.words
    if not words:
        return []
    breaks = turn_breaks(raw, mode, cfg, monologue)
    source = "channel" if mode == "stereo" else "single_track"
    utts: list[Utterance] = []
    turn = 0
    start = 0

    def close(end: int) -> None:
        if end > start:
            utts.append(
                Utterance(
                    idx=len(utts), turn_idx=turn, word_start=start, word_end=end,
                    words=words[start:end], speaker="learner", speaker_source=source,
                )
            )

    for i in range(len(words)):
        if i in breaks:
            close(i)
            start = i
            turn += 1
        if ends_sentence(words[i].w):
            close(i + 1)
            start = i + 1
    close(len(words))
    return utts
