from dsl import build

from smalltalk.config import Config
from smalltalk.models import LanguageSpan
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


def test_korean_run_excluded_from_rate():
    # I went to the | 그 뭐지 공원 | park today.  한국어 구간 3단어 = 0.3*3 + 0.05*2 = 1.0초
    m = analyze_transcript(build("I went to the 그 뭐지 공원 park today."),
                           "learner_only", CFG).metrics
    assert abs(m.speaking_time_s - 3.1) <= 0.01  # 9단어, 한국어 포함 그대로
    assert m.words == 6 and m.syllables == 7 and m.pruned_syllables == 7
    assert m.speech_rate_spm == round(7 / ((3.1 - 1.0) / 60), 1)
    assert m.speech_rate_unpruned_spm == m.speech_rate_spm


def test_pause_inside_korean_run_not_counted():
    # to 뒤 0.5초(한국어 직전)는 세고, 그 와 뭐지 사이 0.4초는 세지 않는다
    m = analyze_transcript(build("I went to |0.5| 그 |0.4| 뭐지 park."),
                           "learner_only", CFG).metrics
    english_min = (m.speaking_time_s - 1.0) / 60  # 그 시작 ~ 뭐지 끝 = 1.0초
    assert m.mean_pause_s == 0.5
    assert m.pause_per_min == round(1 / english_min, 2)
    assert m.mid_clause_pause_per_min == round(1 / english_min, 2)


def test_language_id_span_excluded():
    raw = build("I went to the grow cool mean park.")
    raw.language_spans = [LanguageSpan(1.4, 2.4, ko=0.9, en=0.1)]  # grow cool mean
    m = analyze_transcript(raw, "learner_only", CFG).metrics
    assert abs(m.speaking_time_s - 2.75) <= 0.01
    assert m.words == 5 and m.syllables == 5 and m.pruned_syllables == 5
    assert m.speech_rate_spm == round(5 / ((2.75 - 1.0) / 60), 1)


def test_no_korean_unchanged():
    # 정의를 바꾸기 전 코드로 계산한 값
    t = ("well I I went to the um |0.9| the shop, |0.4| and I go I went |0.3| home."
         " |4.0| it it was uh fine.")
    assert analyze_transcript(build(t), "learner_only", CFG).metrics.to_dict() == {
        "speaking_time_s": 8.35, "words": 18, "syllables": 20, "pruned_syllables": 13,
        "speech_rate_spm": 93.4, "speech_rate_unpruned_spm": 143.7,
        "mid_clause_pause_per_min": 14.37, "pause_per_min": 21.56, "mean_pause_s": 0.533,
        "repetition_per_min": 21.56, "self_correction_per_min": 7.19,
        "filler_per_min": 14.37, "stuck_utterances_per_10min": 93.39, "reuse_rate": None,
        "low_data": True}


def test_turn_gap_excluded_from_speaking_time():
    one = analyze_transcript(build("I went home."), "learner_only", CFG).metrics
    two = analyze_transcript(build("I went home. |5.0| I went home."), "learner_only", CFG).metrics
    assert abs(two.speaking_time_s - 2 * one.speaking_time_s) < 0.02
