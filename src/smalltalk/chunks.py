"""덩어리 표현의 정규화, 슬롯 매칭, 검증 (순수 함수)."""

from __future__ import annotations

import re

from .text import has_hangul, norm

KINDS = ("reaction", "time_buying", "sentence_frame", "topic_shift", "other")
SLOT_TOKENS = {"___": r"\S+(?:\s+\S+){0,5}", "___ed": r"\S+(?:\s+\S+){0,5}",
               "___ing": r"\S+ing(?:\s+\S+){0,5}", "___s": r"\S+s(?:\s+\S+){0,5}"}
_SLOT_RE = re.compile(r"___(?:ing|ed|s)?")


def _tokens(text: str) -> list[str]:
    out = []
    for raw in text.split():
        m = _SLOT_RE.search(raw)
        if m:
            out.append(m.group())
        else:
            t = norm(raw)
            if t:
                out.append(t)
    return out


def normalize_chunk(text: str) -> str:
    return " ".join(_tokens(text))


def is_slot(text: str) -> bool:
    return bool(_SLOT_RE.search(text))


def slot_count(text: str) -> int:
    return sum(1 for t in _tokens(text) if t in SLOT_TOKENS)


def chunk_regex(text: str) -> re.Pattern:
    parts = [SLOT_TOKENS.get(t, re.escape(t)) for t in _tokens(text)]
    return re.compile(r"(?<!\S)" + r"\s+".join(parts) + r"(?!\S)")


def normalize_sentence(text: str) -> str:
    return " ".join(t for t in (norm(w) for w in text.split()) if t)


def example_matches(chunk: str, example: str) -> bool:
    if "___" in example:
        return False
    return bool(chunk_regex(chunk).search(normalize_sentence(example)))


def validate_chunk(text: str, kind: str, example: str, max_words: int = 8) -> list[str]:
    errors = []
    toks = _tokens(text)
    fixed = [t for t in toks if t not in SLOT_TOKENS]
    if not 2 <= len(toks) <= max_words:
        errors.append(f"덩어리는 2~{max_words}단어여야 합니다 (지금 {len(toks)}단어)")
    if len(fixed) < 2:
        errors.append("고정 단어가 2개 이상이어야 합니다")
    if slot_count(text) > 2:
        errors.append("슬롯(___)은 2개까지입니다")
    if has_hangul(text):
        errors.append("덩어리에 한글이 있습니다")
    if kind not in KINDS:
        errors.append(f"kind 는 {', '.join(KINDS)} 중 하나여야 합니다")
    if not example or not example.strip():
        errors.append("예문이 필요합니다")
    else:
        if has_hangul(example):
            errors.append("예문에 한글이 있습니다")
        if len(example.split()) > 20:
            errors.append("예문은 20단어 이하여야 합니다")
        if not example_matches(text, example):
            errors.append(f'예문이 덩어리 "{text}" 의 형태와 맞지 않습니다')
    return errors


def validate_cue(cue: str, chunk: str) -> list[str]:
    errors = []
    if not has_hangul(cue):
        errors.append("단서는 한국어 상황으로 써야 합니다")
    n = len(cue.strip())
    if not 6 <= n <= 60:
        errors.append(f"단서는 6~60자여야 합니다 (지금 {n}자)")
    low = cue.lower()
    leaked = [t for t in _tokens(chunk) if t not in SLOT_TOKENS and len(t) >= 3
              and re.search(rf"(?<![a-z']){re.escape(t)}(?![a-z'])", low)]
    if leaked:
        errors.append(f"단서에 덩어리 단어가 들어 있습니다: {', '.join(leaked)}")
    return errors
