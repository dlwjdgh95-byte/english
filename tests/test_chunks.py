import pytest

from smalltalk.chunks import (
    example_matches, is_slot, normalize_chunk, validate_chunk, validate_cue,
)

GOOD = [
    ("I've been meaning to ___", "sentence_frame", "I've been meaning to sign up for the gym."),
    ("I ended up ___ing", "sentence_frame", "I ended up walking for two hours."),
    ("Let me think.", "time_buying", "Let me think."),
    ("No way!", "reaction", "No way!"),
]


def test_normalize():
    assert normalize_chunk("I’ve been Meaning to ___.") == "i've been meaning to ___"
    assert normalize_chunk("I ended up ___ing") == "i ended up ___ing"
    assert is_slot("I ended up ___ing") and not is_slot("No way!")


@pytest.mark.parametrize("text,kind,example", GOOD)
def test_valid_chunks(text, kind, example):
    assert validate_chunk(text, kind, example) == []


@pytest.mark.parametrize("text,kind,example", [
    ("Wow", "reaction", "Wow"),  # 1단어
    ("a b c d e f g h i", "other", "a b c d e f g h i"),  # 9단어
    ("___ and ___ or ___", "other", "x and y or z"),  # 슬롯 3개
    ("to ___", "other", "to go"),  # 고정 단어 1개
    ("I like 떡볶이", "other", "I like it"),
    ("No way!", "reacton", "No way!"),
])
def test_invalid_chunks(text, kind, example):
    assert validate_chunk(text, kind, example)


def test_example_matches():
    assert example_matches("I ended up ___ing", "I ended up walking for two hours.")
    assert not example_matches("I ended up ___ing", "I ended up walk home.")
    assert example_matches("It's not that ___, it's just that ___",
                           "It's not that I'm lazy, it's just that I'm busy.")
    assert example_matches("No way!", "no way")
    assert not example_matches("I've been meaning to ___", "I've been meaning to ___.")


def test_validate_cue():
    assert validate_cue("계속 하려고 마음만 먹고 못 한 일을 말할 때", "I've been meaning to ___") == []
    assert validate_cue("when you want to say it", "No way!")  # 한글 없음
    assert validate_cue("놀랄 때", "No way!")  # 5자
    assert validate_cue("가" * 61, "No way!")
    assert validate_cue("meaning 을 말할 때 쓰는 표현", "I've been meaning to ___")
