"""토큰 정규화와 어휘 목록."""

from __future__ import annotations

import re

_EDGE = " \t\"'“”‘’.,!?;:()[]{}…"
HANGUL = re.compile(r"[가-힣ㄱ-ㆎ]")

FILLERS = {"um", "uh", "uhm", "umm", "er", "erm", "ah", "eh", "hmm", "mm", "hm"}

CLAUSE_MARKERS = {
    "and", "but", "or", "so", "because", "cause", "'cause", "if", "when",
    "while", "although", "though", "since", "unless", "until", "whereas", "then",
}

CLAUSE_END_PUNCT = tuple(".?!,;:")
SENTENCE_END_PUNCT = tuple(".?!")

EDITING_TERMS = [("i", "mean"), ("sorry",), ("or", "rather"), ("excuse", "me")]

SUBJECT_PRONOUNS = {
    "i", "you", "he", "she", "it", "we", "they", "i'm", "you're", "he's",
    "she's", "it's", "we're", "they're", "i've", "i'd", "i'll", "there's",
    "that's",
}

# 같은 부류 안에서 바꿔 말하면 자기수정 후보로 본다
WORD_CLASSES = [
    {"he", "she"},
    {"in", "on", "at"},
    {"is", "are", "was", "were", "am", "be", "been"},
    {"do", "does", "did"},
    {"have", "has", "had"},
    {"a", "an", "the"},
    {"this", "that", "these", "those"},
    {"i", "you", "we", "they", "he", "she", "it"},
    {"my", "your", "his", "her", "our", "their", "its"},
    {"can", "could", "will", "would", "should", "may", "might", "must"},
]

IRREGULAR_VERBS = [
    {"be", "am", "is", "are", "was", "were", "been", "being"},
    {"have", "has", "had", "having"},
    {"do", "does", "did", "done", "doing"},
    {"go", "goes", "went", "gone", "going"},
    {"get", "gets", "got", "gotten", "getting"},
    {"make", "makes", "made", "making"},
    {"take", "takes", "took", "taken", "taking"},
    {"come", "comes", "came", "coming"},
    {"see", "sees", "saw", "seen", "seeing"},
    {"say", "says", "said", "saying"},
    {"tell", "tells", "told", "telling"},
    {"think", "thinks", "thought", "thinking"},
    {"buy", "buys", "bought", "buying"},
    {"eat", "eats", "ate", "eaten", "eating"},
    {"give", "gives", "gave", "given", "giving"},
    {"know", "knows", "knew", "known", "knowing"},
    {"find", "finds", "found", "finding"},
    {"feel", "feels", "felt", "feeling"},
    {"leave", "leaves", "left", "leaving"},
    {"meet", "meets", "met", "meeting"},
    {"run", "runs", "ran", "running"},
    {"write", "writes", "wrote", "written", "writing"},
]

HELP_PATTERNS = [
    r"\bhow do you say\b",
    r"\bhow (can|do|should) i say\b",
    r"\bhow to say\b",
    r"\bwhat'?s the word\b",
    r"\bwhat is the word\b",
    r"\bwhat do you call\b",
    r"\bhow do you call\b",
    r"\bwhat'?s it called\b",
    r"\bi don'?t know how to (say|explain|express|describe|put)\b",
    r"\bi don'?t know the word\b",
    r"\bi forgot the word\b",
    r"\bi can'?t remember the word\b",
    r"\bin korean\b",
    r"뭐라고 하지",
    r"어떻게 말하",
]


def norm(token: str) -> str:
    t = token.strip().replace("’", "'").replace("‘", "'").lower()
    if t.startswith("[") and t.endswith("]"):
        t = t[1:-1]
    t = t.strip(_EDGE)
    return t


def is_filler(token: str) -> bool:
    return norm(token) in FILLERS


def is_fragment(token: str) -> bool:
    """'th-' 처럼 끊긴 단어."""
    t = token.strip()
    return len(t) > 1 and t.endswith("-") and t[:-1].isalpha()


def ends_clause(token: str) -> bool:
    return token.rstrip("\"'”’)").endswith(CLAUSE_END_PUNCT)


def ends_sentence(token: str) -> bool:
    return token.rstrip("\"'”’)").endswith(SENTENCE_END_PUNCT)


def has_hangul(token: str) -> bool:
    return bool(HANGUL.search(token))


def same_class(a: str, b: str) -> bool:
    return any(a in c and b in c for c in WORD_CLASSES)


def same_verb(a: str, b: str) -> bool:
    return any(a in c and b in c for c in IRREGULAR_VERBS)
