from dsl import build

from smalltalk.config import Config
from smalltalk.models import LanguageSpan
from smalltalk.pipeline import analyze_transcript

CFG = Config()


def events(text, kind=None, spans=None):
    raw = build(text)
    if spans:
        raw.language_spans = spans
    evs = analyze_transcript(raw, "learner_only", CFG).events
    return [e for e in evs if kind is None or e.type == kind]


# 반복
def test_its_its():
    (e,) = events("it's it's really good.", "repetition")
    assert e.evidence["unit"] == "it's" and e.evidence["copies"] == 2
    assert e.evidence["pruned"] == [0]


def test_triple_is_one_event():
    (e,) = events("I I I went there.", "repetition")
    assert e.evidence["copies"] == 3 and e.severity == 0.4


def test_bigram_repetition():
    (e,) = events("I went to the to the park.", "repetition")
    assert e.evidence["unit"] == "to the"


def test_filler_between_copies():
    (e,) = events("it's uh it's fine.", "repetition")
    assert e.evidence["unit"] == "it's"


def test_allowlist_and_numbers_ignored():
    assert events("It was very very good.", "repetition") == []
    assert events("Room 2 2.", "repetition") == []


def test_copies_far_apart_ignored():
    assert events("it's |2.5| it's fine.", "repetition") == []


def test_fragment():
    (e,) = events("I saw th- the dog.", "repetition")
    assert e.evidence.get("fragment") and e.evidence["pruned"] == [2]


# 자기수정
def test_rule_a_editing_term():
    (e,) = events("I went, I mean, I came home.", "self_correction")
    assert e.evidence["rule"] == "A"


def test_rule_b_verb_form():
    (e,) = events("Yesterday I go I went to school.", "self_correction")
    assert e.evidence["rule"] == "B" and e.evidence["reparandum"] == "i go"


def test_rule_c_retrace():
    (e,) = events("I want to I want a coffee.", "self_correction")
    assert e.evidence["rule"] == "C"


def test_rule_d_adjacent_class():
    (e,) = events("It's in on the table.", "self_correction")
    assert e.evidence["rule"] == "D"


def test_self_correction_negatives():
    assert events("I think I can do it.", "self_correction") == []
    assert events("In the morning in the evening.", "self_correction") == []
    assert events("I said that this is good.", "self_correction") == []


# 한국어 전환, 도움 요청
def test_hangul_word():
    (e,) = events("I like 떡볶이 a lot.", "code_switch")
    assert e.evidence["source"] == "hangul" and e.evidence["text"] == "떡볶이"


def test_language_span():
    raw_words = build("I like tteok bokki a lot.").words
    span = LanguageSpan(s=raw_words[2].s, e=raw_words[3].e, ko=0.7, en=0.2, ko_text="떡볶이")
    (e,) = events("I like tteok bokki a lot.", "code_switch", [span])
    assert (e.word_start, e.word_end) == (2, 3)
    weak = LanguageSpan(s=span.s, e=span.e, ko=0.5, en=0.4)
    assert events("I like tteok bokki a lot.", "code_switch", [weak]) == []


def test_help_phrases():
    for text in ["How do you say this?", "What's the word for it?",
                 "I don't know how to explain it.", "It's like, in Korean, hmm."]:
        assert len(events(text, "help_request")) == 1, text
    (e,) = events("Um how do you say it?", "help_request")
    assert (e.word_start, e.word_end) == (1, 4)


# 긴 휴지
def test_long_pause_mid_clause_vs_boundary():
    (e,) = events("I went to the |1.0| park.", "long_pause")
    assert e.evidence["mid_clause"] and e.word_start == 3
    assert events("I went home, |1.0| and slept.", "long_pause") == []
    (e,) = events("I went home, |2.2| and slept.", "long_pause")
    assert not e.evidence["mid_clause"]


def test_long_pause_between_sentences_attaches_to_next():
    evs = events("I went home. |2.5| It was late.", "long_pause")
    assert len(evs) == 1 and evs[0].utterance_idx == 1
