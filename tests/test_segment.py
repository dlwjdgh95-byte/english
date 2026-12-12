from dsl import build

from smalltalk.config import SegmentConfig
from smalltalk.models import Region
from smalltalk.segment import segment

CFG = SegmentConfig()


def test_sentence_split():
    utts = segment(build("How are you? I'm fine. Thanks"), "learner_only", CFG)
    assert [u.text for u in utts] == ["How are you?", "I'm fine.", "Thanks"]
    assert {u.turn_idx for u in utts} == {0}


def test_long_gap_splits_turn():
    utts = segment(build("I went |3.0| to the park."), "learner_only", CFG)
    assert [u.turn_idx for u in utts] == [0, 1]


def test_stereo_partner_speech_splits_turn():
    raw = build("I went |1.0| to the park.")
    gap_s = raw.words[1].e
    raw.partner_regions = [Region(gap_s + 0.2, gap_s + 0.6)]
    assert [u.turn_idx for u in segment(raw, "stereo", CFG)] == [0, 1]
    raw.partner_regions = [Region(gap_s + 0.2, gap_s + 0.4)]  # 0.2초 소리는 무시
    assert [u.turn_idx for u in segment(raw, "stereo", CFG)] == [0]
    assert segment(raw, "stereo", CFG)[0].speaker_source == "channel"
