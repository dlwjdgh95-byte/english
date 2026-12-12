from dsl import build

from smalltalk.config import Config
from smalltalk.models import RawTranscript, Region, Word
from smalltalk.pipeline import analyze_transcript

CFG = Config()


def pauses(text, **kw):
    return analyze_transcript(build(text, **kw), "learner_only", CFG).pauses


def test_threshold_boundary():
    assert pauses("I went |0.24| home.") == []
    (p,) = pauses("I went |0.26| home.")
    assert p.duration_s == 0.26 and p.mid_clause


def test_after_comma_is_boundary():
    (p,) = pauses("Yeah, |0.5| I went home.")
    assert not p.mid_clause


def test_before_marker_is_boundary():
    (p,) = pauses("I stayed home |0.5| because it rained.")
    assert not p.mid_clause


def test_marker_with_comma_stays_mid_clause():
    (p,) = pauses("And, |0.5| I went home.")
    assert p.mid_clause


def test_filler_next_to_pause_is_skipped_for_position():
    (p,) = pauses("I stayed home um |0.5| because it rained.")
    assert not p.mid_clause


def test_pause_between_sentences_not_within_utterance():
    (p,) = pauses("I went home. |0.6| It was late.")
    assert not p.within_utterance and not p.mid_clause


def test_leading_and_trailing_silence_ignored():
    assert pauses("|1.0| I went home. |1.0|") == []


def test_turn_gap_is_not_a_pause():
    assert pauses("I went home. |3.5| Yes I did.") == []


def test_two_silences_on_one_boundary_merge():
    # 단어 경계가 번져도 같은 경계의 침묵은 합친다
    words = [Word("I", 0.0, 0.3), Word("went", 0.35, 1.5), Word("home.", 1.55, 1.85)]
    regions = [Region(0.0, 0.4), Region(0.5, 0.6), Region(0.8, 1.85)]
    raw = RawTranscript(words=words, duration_s=2.0, speech_regions=regions)
    res = analyze_transcript(raw, "learner_only", CFG)
    assert [round(p.duration_s, 2) for p in res.pauses] == [0.3]
    assert res.pauses[0].after_word == 0


def test_dropped_words_do_not_create_false_pause():
    # Whisper 가 'uh uh' 를 지워 단어 간격은 1초지만, VAD 로는 계속 말하고 있었다
    words = [Word("I", 0.0, 0.3), Word("went", 1.3, 1.6), Word("home.", 1.65, 1.95)]
    raw = RawTranscript(words=words, duration_s=2.0, speech_regions=[Region(0.0, 1.95)])
    assert analyze_transcript(raw, "learner_only", CFG).pauses == []
    raw.speech_regions = None
    res = analyze_transcript(raw, "learner_only", CFG)
    assert res.pause_source == "word_gap" and len(res.pauses) == 1


def test_word_gap_fallback():
    (p,) = pauses("I went |0.5| home.", regions=False)
    assert abs(p.duration_s - 0.5) < 1e-6
