from dsl import build

from smalltalk.config import Config
from smalltalk.pipeline import analyze_transcript

CFG = Config()


def test_hand_computed():
    # "it's it's um I went to the |0.6| park, |0.3| yeah."
    raw = build("it's it's um I went to the |0.6| park, |0.3| yeah.")
    m = analyze_transcript(raw, "learner_only", CFG).metrics
    # 단어 9개 * 0.3 + 사이 간격 6 * 0.05 + 휴지 0.9 = 3.9초
    assert abs(m.speaking_time_s - 3.9) <= 0.01
    assert m.words == 8  # um 제외
    assert m.syllables == 9  # 모두 1음절, um 포함
    assert m.pruned_syllables == 7  # 앞의 it's 와 um 제외
    minutes = m.speaking_time_s / 60
    assert m.speech_rate_spm == round(7 / minutes, 1)
    assert m.speech_rate_unpruned_spm == round(9 / minutes, 1)
    assert m.mid_clause_pause_per_min == round(1 / minutes, 2)
    assert m.pause_per_min == round(2 / minutes, 2)
    assert m.mean_pause_s == 0.45
    assert m.repetition_per_min == round(1 / minutes, 2)
    assert m.filler_per_min == round(1 / minutes, 2)
    assert m.low_data


def test_empty():
    raw = build("")
    m = analyze_transcript(raw, "learner_only", CFG).metrics
    assert m.speaking_time_s == 0 and m.speech_rate_spm is None and m.low_data


def test_not_low_data_after_30s():
    text = " ".join(["I went home."] * 40)
    m = analyze_transcript(build(text), "learner_only", CFG).metrics
    assert not m.low_data and m.speaking_time_s > 30


def test_turn_gap_excluded_from_speaking_time():
    one = analyze_transcript(build("I went home."), "learner_only", CFG).metrics
    two = analyze_transcript(build("I went home. |5.0| I went home."), "learner_only", CFG).metrics
    assert abs(two.speaking_time_s - 2 * one.speaking_time_s) < 0.02
