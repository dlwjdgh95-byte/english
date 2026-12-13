"""침묵 구간을 단어 경계에 붙이고, 절 중간인지 판정한다.

휴지는 가능하면 VAD 음성 구간에서 잰다. Whisper 가 'uh', 반복을 지우면
단어 사이 간격이 실제보다 긴 휴지로 보이기 때문이다.
"""

from __future__ import annotations

from .config import PauseConfig
from .models import Pause, Region, Utterance, Word
from .text import CLAUSE_MARKERS, ends_clause, is_filler, norm

CLAUSE_METHOD = "punct+marker.v1"


def _silences(regions: list[Region], s: float, e: float) -> list[tuple[float, float]]:
    """[s, e] 안에서 음성 구간이 아닌 부분."""
    out = []
    cur = s
    for r in sorted(regions, key=lambda r: r.s):
        if r.e <= cur:
            continue
        if r.s >= e:
            break
        if r.s > cur:
            out.append((cur, min(r.s, e)))
        cur = max(cur, r.e)
    if cur < e:
        out.append((cur, e))
    return out


def is_mid_clause(words: list[Word], k: int) -> bool:
    """단어 k 와 k+1 사이 휴지가 절 중간이면 True."""
    left = k
    while left >= 0 and is_filler(words[left].w):
        left -= 1
    right = k + 1
    while right < len(words) and is_filler(words[right].w):
        right += 1
    if left < 0 or right >= len(words):
        return False
    lw = words[left].w
    if ends_clause(lw) and norm(lw) not in CLAUSE_MARKERS:
        return False
    if norm(words[right].w) in CLAUSE_MARKERS:
        return False
    return True


def find_pauses(
    words: list[Word],
    turns: list[tuple[int, int]],
    utterance_ends: set[int],
    regions: list[Region] | None,
    cfg: PauseConfig,
) -> tuple[list[Pause], str]:
    """turns: 차례별 (시작, 끝) 단어 인덱스. 차례 사이 침묵은 휴지로 세지 않는다."""
    pauses: list[Pause] = []
    source = "vad" if regions is not None else "word_gap"
    for t_start, t_end in turns:
        if t_end - t_start < 2:
            continue
        by_boundary: dict[int, list[tuple[float, float]]] = {}
        if regions is not None:
            span_s, span_e = words[t_start].s, words[t_end - 1].e
            mids = [
                (words[k].s + words[k].e) / 2 for k in range(t_start, t_end)
            ]
            for s, e in _silences(regions, span_s, span_e):
                if e - s <= 0:
                    continue
                m = (s + e) / 2
                # 침묵 중점을 감싸는 두 단어의 중점 사이 경계를 찾는다
                for j in range(len(mids) - 1):
                    if mids[j] <= m < mids[j + 1]:
                        by_boundary.setdefault(t_start + j, []).append((s, e))
                        break
        else:
            for k in range(t_start, t_end - 1):
                s, e = words[k].e, words[k + 1].s
                if e > s:
                    by_boundary[k] = [(s, e)]
        for k, spans in sorted(by_boundary.items()):
            dur = sum(e - s for s, e in spans)
            if dur < cfg.min_pause_s:
                continue
            pauses.append(
                Pause(
                    after_word=k,
                    start_s=min(s for s, _ in spans),
                    end_s=max(e for _, e in spans),
                    duration_s=round(dur, 3),
                    mid_clause=is_mid_clause(words, k),
                    within_utterance=k not in utterance_ends,
                )
            )
    return pauses, source


def turn_spans(utts: list[Utterance]) -> list[tuple[int, int]]:
    spans: dict[int, list[int]] = {}
    for u in utts:
        sp = spans.setdefault(u.turn_idx, [u.word_start, u.word_end])
        sp[0] = min(sp[0], u.word_start)
        sp[1] = max(sp[1], u.word_end)
    return [tuple(v) for _, v in sorted(spans.items())]


def utterance_last_words(utts: list[Utterance]) -> set[int]:
    return {u.word_end - 1 for u in utts}
