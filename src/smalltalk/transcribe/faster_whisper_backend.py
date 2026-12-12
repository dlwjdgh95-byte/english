"""faster-whisper 로컬 전사. faster_whisper 를 import 하는 유일한 모듈이다.

- 단어 타임스탬프와 함께 영어로 전사한다. 반복·채움말을 덜 지우도록 hotwords 에
  말더듬 문체 예문을 넣는다(완전한 해결책은 아니다).
- 휴지는 단어 간격이 아니라 별도 VAD(Silero, speech_pad_ms=0) 음성 구간으로 잰다.
- 확률 낮은 단어가 이어지는 구간은 언어 판별을 다시 해서 한국어 전환을 찾는다.
"""

from __future__ import annotations

from pathlib import Path

from ..config import TranscribeConfig
from ..models import LanguageSpan, RawTranscript, Region, Word

SR = 16000


class FasterWhisperTranscriber:
    def __init__(self, cfg: TranscribeConfig):
        try:
            from faster_whisper import WhisperModel
        except ImportError as e:  # pragma: no cover
            raise SystemExit(
                "faster-whisper 가 설치되어 있지 않습니다. "
                "pip install \"smalltalk[whisper]\" 로 설치해 주세요."
            ) from e
        self.cfg = cfg
        self.model = WhisperModel(cfg.model, device=cfg.device, compute_type=cfg.compute_type)

    def settings(self) -> dict:
        c = self.cfg
        return {
            "language": c.language, "beam_size": c.beam_size, "word_timestamps": True,
            "condition_on_previous_text": False, "vad_filter": True,
            "hotwords": c.hotwords, "initial_prompt": c.initial_prompt,
            "pause_vad": {"threshold": c.vad_threshold, "min_silence_ms": c.vad_min_silence_ms,
                          "min_speech_ms": c.vad_min_speech_ms, "speech_pad_ms": 0},
            "compute_type": c.compute_type, "device": c.device,
        }

    def _regions(self, audio) -> list[Region]:
        from faster_whisper.vad import VadOptions, get_speech_timestamps

        opts = VadOptions(
            threshold=self.cfg.vad_threshold,
            min_silence_duration_ms=self.cfg.vad_min_silence_ms,
            min_speech_duration_ms=self.cfg.vad_min_speech_ms,
            speech_pad_ms=0,
        )
        return [Region(s=r["start"] / SR, e=r["end"] / SR)
                for r in get_speech_timestamps(audio, opts)]

    def _korean_probe(self, audio, words: list[Word]) -> list[LanguageSpan]:
        c = self.cfg
        spans: list[LanguageSpan] = []
        runs: list[tuple[int, int]] = []
        i = 0
        while i < len(words):
            if words[i].p < c.korean_probe_max_prob:
                j = i
                while j + 1 < len(words) and words[j + 1].p < c.korean_probe_max_prob:
                    j += 1
                if j - i + 1 >= c.korean_probe_min_words or words[j].e - words[i].s >= 0.6:
                    runs.append((i, j))
                i = j + 1
            else:
                i += 1
        for a, b in runs:
            s, e = max(0.0, words[a].s - 0.2), words[b].e + 0.2
            if e - s < 1.0:
                pad = (1.0 - (e - s)) / 2
                s, e = max(0.0, s - pad), e + pad
            clip = audio[int(s * SR):int(e * SR)]
            _, _, probs = self.model.detect_language(audio=clip)
            p = dict(probs)
            ko, en = float(p.get("ko", 0.0)), float(p.get("en", 0.0))
            ko_text = None
            if ko > en:
                segs, _ = self.model.transcribe(clip, language="ko", beam_size=c.beam_size)
                ko_text = " ".join(seg.text.strip() for seg in segs) or None
            spans.append(LanguageSpan(s=words[a].s, e=words[b].e, ko=round(ko, 3),
                                      en=round(en, 3), ko_text=ko_text))
        return spans

    def transcribe(self, path: Path, speaker_mode: str,
                   learner_channel: int | None) -> RawTranscript:
        from faster_whisper.audio import decode_audio

        partner_regions = None
        if speaker_mode == "stereo":
            left, right = decode_audio(str(path), sampling_rate=SR, split_stereo=True)
            audio, partner = (left, right) if learner_channel == 0 else (right, left)
            partner_regions = self._regions(partner)
        else:
            audio = decode_audio(str(path), sampling_rate=SR)
        c = self.cfg
        segments, info = self.model.transcribe(
            audio, language=c.language, beam_size=c.beam_size, word_timestamps=True,
            condition_on_previous_text=False, vad_filter=True,
            hotwords=c.hotwords or None, initial_prompt=c.initial_prompt or None,
        )
        words = [
            Word(w=w.word.strip(), s=round(w.start, 3), e=round(w.end, 3),
                 p=round(w.probability, 3))
            for seg in segments for w in (seg.words or []) if w.word.strip()
        ]
        spans = self._korean_probe(audio, words) if c.korean_probe else []
        return RawTranscript(
            words=words, duration_s=round(len(audio) / SR, 3),
            speech_regions=self._regions(audio), partner_regions=partner_regions,
            language_spans=spans, backend="faster-whisper", model=c.model,
            settings=self.settings(),
        )
