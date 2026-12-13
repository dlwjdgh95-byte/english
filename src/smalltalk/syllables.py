"""영어 음절 수 추정. 규칙 기반이라 단어에 따라 ±1 오차가 있다.

같은 사람의 추세 비교용이며, 절대값 비교에는 쓰지 않는다.
"""

from __future__ import annotations

import re

from .text import HANGUL, norm

OVERRIDES = {
    # 축약형
    "i'm": 1, "i've": 1, "i'll": 1, "i'd": 1, "you're": 1, "you've": 1,
    "you'll": 1, "you'd": 1, "he's": 1, "she's": 1, "it's": 1, "we're": 1,
    "they're": 1, "we've": 1, "they've": 1, "that's": 1, "there's": 1,
    "what's": 1, "let's": 1, "don't": 1, "won't": 1, "can't": 1, "ain't": 1,
    "didn't": 2, "doesn't": 2, "isn't": 2, "wasn't": 2, "aren't": 1,
    "weren't": 1, "haven't": 2, "hasn't": 2, "hadn't": 2, "couldn't": 2,
    "wouldn't": 2, "shouldn't": 2, "mustn't": 2, "y'all": 1, "gonna": 2,
    "wanna": 2, "gotta": 2, "'cause": 1, "cause": 1,
    # 규칙이 틀리기 쉬운 단어
    "people": 2, "business": 2, "every": 2, "everyone": 3, "everything": 3,
    "everybody": 4, "different": 3, "idea": 3, "ideas": 3, "being": 2,
    "area": 3, "really": 2, "actually": 4, "usually": 4, "probably": 3,
    "family": 3, "favorite": 3, "favourite": 3, "interesting": 4,
    "comfortable": 4, "vegetable": 4, "chocolate": 3, "camera": 3,
    "restaurant": 3, "evening": 2, "several": 3, "general": 3,
    "especially": 4, "naturally": 4, "basically": 4, "literally": 4,
    "beautiful": 3, "quiet": 2, "science": 2, "create": 2, "created": 3,
    "video": 3, "radio": 3, "piano": 3, "museum": 3, "korea": 3,
    "korean": 3, "seoul": 1, "user": 2, "the": 1, "are": 1, "were": 1,
    "fire": 1, "hour": 1, "hours": 1, "our": 1, "every day": 3,
    "someone": 2, "something": 2, "sometimes": 2, "somewhere": 2,
    "anyone": 3, "maybe": 2, "okay": 2, "ok": 2, "yes": 1, "yeah": 1,
    "whole": 1, "once": 1, "one": 1, "two": 1, "eye": 1, "eyes": 1,
    "lives": 1, "live": 1, "loved": 1, "liked": 1, "used": 1, "tired": 2,
    "poem": 2, "poet": 2, "lion": 2, "being's": 2, "doing": 2, "going": 2,
    "seeing": 2, "saying": 2, "playing": 2, "trying": 2, "flying": 2,
    "buying": 2, "staying": 2, "studying": 3, "enjoying": 3,
    "media": 3, "via": 2, "real": 1, "deal": 1, "ice": 1, "office": 2,
    "since": 1, "sense": 1, "else": 1, "because": 2, "therefore": 2,
    "whatever": 3, "however": 3, "wednesday": 2, "february": 4,
    "january": 4, "library": 3, "every time": 3, "temperature": 4,
    "different": 3, "experience": 4, "minute": 2, "minutes": 2,
    "nineteen": 2, "nine": 1, "hundred": 2, "thousand": 2, "ninety": 2, "seventy": 3, "seventeen": 3,
    "excited": 3, "decided": 3, "wanted": 2, "needed": 2, "started": 2,
}

ONES = ["zero", "one", "two", "three", "four", "five", "six", "seven", "eight",
        "nine", "ten", "eleven", "twelve", "thirteen", "fourteen", "fifteen",
        "sixteen", "seventeen", "eighteen", "nineteen"]
TENS = ["", "", "twenty", "thirty", "forty", "fifty", "sixty", "seventy",
        "eighty", "ninety"]

_VOWELS = re.compile(r"[aeiouy]+")


def _spell_number(n: int) -> list[str]:
    if n < 20:
        return [ONES[n]]
    if n < 100:
        return [TENS[n // 10]] + ([] if n % 10 == 0 else [ONES[n % 10]])
    if n < 1000:
        rest = n % 100
        return [ONES[n // 100], "hundred"] + ([] if rest == 0 else _spell_number(rest))
    if n < 1_000_000:
        rest = n % 1000
        return _spell_number(n // 1000) + ["thousand"] + (
            [] if rest == 0 else _spell_number(rest)
        )
    return ["million"]


def _number_syllables(digits: str) -> int:
    n = int(digits)
    if len(digits) == 4 and 1100 <= n <= 2099 and n % 100 != 0 and not (2000 <= n <= 2009):
        words = _spell_number(n // 100) + _spell_number(n % 100)  # 1998 → nineteen ninety-eight
    else:
        words = _spell_number(n)
    return sum(_word_syllables(w) for w in words)


def _word_syllables(w: str) -> int:
    if w in OVERRIDES:
        return OVERRIDES[w]
    if w.endswith("'s") and w[:-2] in OVERRIDES:
        return OVERRIDES[w[:-2]]
    base = w.replace("'", "")
    groups = _VOWELS.findall(base)
    count = len(groups)
    if count == 0:
        return 1 if base else 0
    # 끝 묵음 e (자음+le 는 음절이라 그대로 둔다: table, little)
    if base.endswith("e") and not base.endswith(("ee", "ye")) and count > 1:
        consonant_le = base.endswith("le") and len(base) > 2 and base[-3] not in "aeiouy"
        if not consonant_le:
            count -= 1
    # -ed: t/d 뒤가 아니면 음절 아님
    if base.endswith("ed") and len(base) > 3 and base[-3] not in "td" and count > 1:
        count -= 1
    # -es: 치찰음 뒤가 아니면 음절 아님
    elif base.endswith("es") and len(base) > 3 and count > 1:
        stem = base[:-2]
        if not stem.endswith(("s", "x", "z", "ch", "sh", "ge", "ce", "se", "ze")):
            count -= 1
    return max(1, count)


def count_syllables(token: str) -> int:
    t = norm(token)
    if not t:
        return 0
    if HANGUL.search(t):
        return len(re.findall(r"[가-힣]", t)) or 1
    total = 0
    for part in re.split(r"[-/]", t):
        if not part:
            continue
        if part.isdigit():
            total += _number_syllables(part)
        elif re.fullmatch(r"\d+(st|nd|rd|th|s)", part):
            total += _number_syllables(re.match(r"\d+", part).group())
        elif re.fullmatch(r"[\d.,%$]+", part):
            total += sum(_number_syllables(d) for d in re.findall(r"\d+", part)) or 1
        else:
            total += _word_syllables(part)
    return total
