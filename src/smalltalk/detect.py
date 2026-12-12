"""막힘 후보 탐지기 다섯 가지.

- long_pause: 절 중간 긴 휴지, 또는 아주 긴 경계 휴지
- repetition: "it's it's", "to the to the", "th- the"
- self_correction: "I go I went", "I want to I want a", "in on the"
- code_switch: 한국어로 바뀐 구간
- help_request: "how do you say" 같은 도움 요청

모두 후보일 뿐이다. 자기수정은 일부러 정밀도를 낮게 두었고, 2단계에서 사용자가 고른다.
"""

from __future__ import annotations

import re

from .config import DetectConfig, PauseConfig
from .models import LanguageSpan, Pause, StuckEvent, Utterance
from .text import (
    EDITING_TERMS, HELP_PATTERNS, SUBJECT_PRONOUNS, has_hangul, is_filler,
    is_fragment, norm, same_class, same_verb,
)

D_CLASSES = [
    {"he", "she"}, {"in", "on", "at"}, {"is", "are", "was", "were"},
    {"do", "does", "did"}, {"have", "has"}, {"a", "an", "the"},
]


def _tokens(u: Utterance) -> list[tuple[int, str]]:
    """(발화 안 단어 인덱스, 정규화 토큰). 채움말과 한글 단어는 뺀다."""
    return [
        (i, norm(w.w)) for i, w in enumerate(u.words)
        if not is_filler(w.w) and not has_hangul(w.w) and norm(w.w)
    ]


def _event(u: Utterance, type_: str, a: int, b: int, severity: float,
           confidence: float, **evidence) -> StuckEvent:
    return StuckEvent(
        type=type_, utterance_idx=u.idx, start_s=u.words[a].s, end_s=u.words[b].e,
        word_start=a, word_end=b, severity=round(severity, 3),
        confidence=confidence, evidence=evidence,
    )


def detect_long_pauses(utts: list[Utterance], pauses: list[Pause],
                       cfg: PauseConfig) -> list[StuckEvent]:
    events = []
    by_end = {u.word_end - 1: u for u in utts}
    for p in pauses:
        if p.within_utterance:
            u = next(u for u in utts if u.word_start <= p.after_word < u.word_end - 1)
            local = p.after_word - u.word_start
            mid = p.mid_clause
            threshold = cfg.long_mid_clause_s if mid else cfg.long_boundary_s
            if p.duration_s < threshold:
                continue
            a, b = local, local + 1
        else:
            prev = by_end[p.after_word]
            nxt = next((u for u in utts if u.idx == prev.idx + 1
                        and u.turn_idx == prev.turn_idx), None)
            if nxt is None or p.duration_s < cfg.long_boundary_s:
                continue
            u, a, b, mid = nxt, 0, 0, False
        sev = min(1.0, p.duration_s / 3.0) * (1.0 if mid else 0.6)
        events.append(StuckEvent(
            type="long_pause", utterance_idx=u.idx, start_s=p.start_s, end_s=p.end_s,
            word_start=a, word_end=b, severity=round(sev, 3), confidence=0.9,
            evidence={"duration_s": p.duration_s, "mid_clause": mid,
                      "after_word": a if p.within_utterance else None},
        ))
    return events


def detect_repetitions(u: Utterance, cfg: DetectConfig) -> list[StuckEvent]:
    toks = _tokens(u)
    words = u.words
    events = []
    i = 0
    while i < len(toks):
        found = False
        for size in (3, 2, 1):
            if i + 2 * size > len(toks):
                continue
            unit = [t for _, t in toks[i:i + size]]
            if size == 1 and (unit[0] in cfg.repetition_allowlist or unit[0].isdigit()):
                continue
            copies = 1
            while (i + (copies + 1) * size <= len(toks)
                   and [t for _, t in toks[i + copies * size:i + (copies + 1) * size]] == unit):
                copies += 1
            if copies < 2:
                continue
            first = toks[i][0]
            last = toks[i + copies * size - 1][0]
            if words[last].e - words[first].s > cfg.repetition_max_span_s * (copies - 1):
                continue
            last_copy_start = toks[i + (copies - 1) * size][0]
            pruned = [k for k, _ in toks[i:i + (copies - 1) * size]]
            sev = min(0.6, 0.3 + 0.1 * (copies - 2))
            events.append(_event(u, "repetition", first, last, sev, 0.8,
                                 unit=" ".join(unit), copies=copies, pruned=pruned,
                                 kept_from=last_copy_start))
            i += copies * size
            found = True
            break
        if found:
            continue
        # 끊긴 단어: "th- the"
        idx, tok = toks[i]
        if is_fragment(words[idx].w) and i + 1 < len(toks) and toks[i + 1][1].startswith(tok[:-1]):
            events.append(_event(u, "repetition", idx, toks[i + 1][0], 0.3, 0.7,
                                 unit=toks[i + 1][1], copies=2, pruned=[idx], fragment=True))
        i += 1
    return events


def _similar(a: str, b: str) -> bool:
    if a == b:
        return False
    if same_class(a, b) or same_verb(a, b):
        return True
    n = 0
    for x, y in zip(a, b):
        if x != y:
            break
        n += 1
    return n >= 3


def _editing_term_at(toks: list[tuple[int, str]], k: int) -> int:
    """toks[k] 에서 시작하는 편집어 길이. 없으면 0."""
    for term in EDITING_TERMS:
        if tuple(t for _, t in toks[k:k + len(term)]) == term:
            return len(term)
    return 0


def detect_self_corrections(u: Utterance, cfg: DetectConfig) -> list[StuckEvent]:
    toks = _tokens(u)
    words = u.words
    n = len(toks)
    found: list[StuckEvent] = []
    used: set[int] = set()

    def add(i: int, j: int, rule: str, conf: float, end_tok: int) -> None:
        if i in used:
            return
        a, b = toks[i][0], toks[min(end_tok, n - 1)][0]
        if words[b].e - words[a].s > cfg.self_correction_max_span_s:
            return
        used.add(i)
        pruned = [k for k, _ in toks[i:j]]
        found.append(_event(u, "self_correction", a, b, 0.4, conf, rule=rule,
                            reparandum=" ".join(t for _, t in toks[i:j]),
                            repair=" ".join(t for _, t in toks[j:end_tok + 1]),
                            pruned=pruned))

    for i in range(n):
        # 규칙 D: 같은 부류의 서로 다른 단어가 붙어 있음 ("in on the")
        if i + 1 < n:
            a, b = toks[i][1], toks[i + 1][1]
            if a != b and any(a in c and b in c for c in D_CLASSES):
                add(i, i + 1, "D", 0.5, i + 1)
                continue
        for j in range(i + 2, min(n, i + cfg.self_correction_max_distance + 1)):
            if toks[i][1] != toks[j][1]:
                continue
            between = range(i + 1, j)
            # 규칙 A: 사이에 편집어 ("I went, I mean, I came")
            if any(_editing_term_at(toks, k) for k in between):
                add(i, j, "A", 0.8, min(j + 1, n - 1))
                break
            # 규칙 C: 주어로 시작하는 두 단어 되짚기 ("I want to I want a")
            if (toks[i][1] in SUBJECT_PRONOUNS and j + 1 < n and i + 1 < j
                    and toks[i + 1][1] == toks[j + 1][1] and 1 <= j - i - 2 <= 2):
                add(i, j, "C", 0.5, min(j + 2, n - 1))
                break
            # 규칙 B: 바로 뒤 단어가 비슷하지만 다름 ("I go I went")
            if j + 1 < n and j == i + 2 and _similar(toks[i + 1][1], toks[j + 1][1]):
                add(i, j, "B", 0.6, j + 1)
                break
    return found


def detect_code_switch(u: Utterance, spans: list[LanguageSpan],
                       cfg: DetectConfig) -> list[StuckEvent]:
    events = []
    k = 0
    words = u.words
    while k < len(words):
        if has_hangul(words[k].w):
            m = k
            while m + 1 < len(words) and has_hangul(words[m + 1].w):
                m += 1
            events.append(_event(u, "code_switch", k, m, 0.9, 0.9, source="hangul",
                                 text=" ".join(w.w for w in words[k:m + 1]),
                                 pruned=list(range(k, m + 1))))
            k = m + 1
        else:
            k += 1
    for sp in spans:
        if sp.ko < cfg.code_switch_min_ko or sp.ko <= sp.en:
            continue
        idx = [i for i, w in enumerate(words) if w.e > sp.s and w.s < sp.e]
        if not idx:
            continue
        a, b = idx[0], idx[-1]
        if any(e.word_start is not None and e.word_start <= b and a <= e.word_end
               for e in events):
            continue
        events.append(_event(u, "code_switch", a, b, 0.9, round(sp.ko, 2),
                             source="language_id", ko=sp.ko, en=sp.en,
                             ko_text=sp.ko_text, pruned=list(range(a, b + 1))))
    return events


def detect_help_requests(u: Utterance, cfg: DetectConfig) -> list[StuckEvent]:
    parts, starts = [], []
    pos = 0
    for w in u.words:
        t = norm(w.w)
        starts.append(pos)
        parts.append(t)
        pos += len(t) + 1
    text = " ".join(parts)
    events = []
    for pat in HELP_PATTERNS + list(cfg.extra_help_phrases):
        for m in re.finditer(pat, text):
            a = max(i for i, s in enumerate(starts) if s <= m.start())
            b = max(i for i, s in enumerate(starts) if s < m.end())
            if any(e.word_start <= b and a <= e.word_end for e in events):
                continue
            events.append(_event(u, "help_request", a, b, 1.0, 0.9, phrase=m.group()))
    return events


def detect_all(utts: list[Utterance], pauses: list[Pause], spans: list[LanguageSpan],
               dcfg: DetectConfig, pcfg: PauseConfig) -> list[StuckEvent]:
    events = detect_long_pauses(utts, pauses, pcfg)
    for u in utts:
        if u.speaker != "learner":
            continue
        events += detect_repetitions(u, dcfg)
        events += detect_self_corrections(u, dcfg)
        events += detect_code_switch(u, spans, dcfg)
        events += detect_help_requests(u, dcfg)
    events.sort(key=lambda e: (e.start_s, e.type))
    return events


def rank_utterances(utts: list[Utterance], events: list[StuckEvent]) -> list[tuple[Utterance, float, list[StuckEvent]]]:
    by_utt: dict[int, list[StuckEvent]] = {}
    for e in events:
        by_utt.setdefault(e.utterance_idx, []).append(e)
    ranked = [(u, round(sum(e.severity for e in by_utt[u.idx]), 3), by_utt[u.idx])
              for u in utts if u.idx in by_utt]
    ranked.sort(key=lambda x: (-x[1], x[0].start_s))
    return ranked
