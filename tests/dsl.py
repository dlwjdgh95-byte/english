"""한 줄 문장으로 전사 픽스처를 만든다.

    build("it's it's |0.9| really good.")

단어마다 0.3초, 단어 사이 0.05초(음성 구간 안). |초| 는 그 길이의 침묵.
"""

from smalltalk.models import RawTranscript, Region, Word

WORD = 0.3
GAP = 0.05


def build(text: str, *, regions: bool = True, p: float = 0.9) -> RawTranscript:
    words: list[Word] = []
    regs: list[Region] = []
    t = 0.0
    reg_start = 0.0
    after_pause = False
    for tok in text.split():
        if tok.startswith("|") and tok.endswith("|"):
            gap = float(tok.strip("|"))
            after_pause = True
            if words:
                t = words[-1].e
                regs.append(Region(reg_start, t))
                t += gap
                reg_start = t
            else:
                t += gap
                reg_start = t
            continue
        if words and not after_pause:
            t = words[-1].e + GAP
        after_pause = False
        words.append(Word(tok, round(t, 3), round(t + WORD, 3), p))
        t += WORD
    if words:
        regs.append(Region(reg_start, words[-1].e))
    return RawTranscript(
        words=words, duration_s=round(t + 0.5, 3),
        speech_regions=regs if regions else None,
    )
