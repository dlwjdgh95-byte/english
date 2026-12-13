import pytest

from smalltalk.syllables import count_syllables

CASES = {
    "cat": 1, "water": 2, "banana": 3, "beautiful": 3, "make": 1, "made": 1,
    "table": 2, "little": 2, "whale": 1, "wanted": 2, "needed": 2, "played": 1,
    "jumped": 1, "boxes": 2, "watches": 2, "makes": 1, "likes": 1, "didn't": 2,
    "don't": 1, "it's": 1, "I'm": 1, "people": 2, "every": 2, "different": 3,
    "idea": 3, "the": 1, "be": 1, "see": 1, "free": 1, "happy": 2,
    "yesterday": 3, "computer": 3, "really,": 2, "\"Hello!\"": 2, "15": 2,
    "1998": 5, "2024": 5, "70": 3, "100": 3, "한국어": 3, "": 0, "um": 1,
    "twenty-one": 3,
}


@pytest.mark.parametrize("word,n", CASES.items())
def test_count(word, n):
    assert count_syllables(word) == n
