"""임계값과 단어 목록. config.toml 로 덮어쓸 수 있고, 지표 스냅숏마다 전체 값을 저장한다."""

from __future__ import annotations

import os
import tomllib
from dataclasses import asdict, dataclass, field, fields, is_dataclass
from pathlib import Path
from typing import Any

DEFAULT_PROMPT = (
    "Um, uh, so I I think it's it's like, you know, I mean, I go I went there."
)


@dataclass
class TranscribeConfig:
    model: str = "small"
    device: str = "cpu"
    compute_type: str = "int8"
    language: str = "en"
    beam_size: int = 5
    hotwords: str = DEFAULT_PROMPT
    initial_prompt: str = DEFAULT_PROMPT
    # 휴지 측정용 VAD. speech_pad_ms 가 0이 아니면 짧은 휴지가 지워진다.
    vad_threshold: float = 0.5
    vad_min_silence_ms: int = 200
    vad_min_speech_ms: int = 100
    # 한국어 전환 탐지: 확률 낮은 단어가 연속될 때 언어 판별
    korean_probe: bool = True
    korean_probe_max_prob: float = 0.4
    korean_probe_min_words: int = 2


@dataclass
class SegmentConfig:
    turn_gap_s: float = 3.0  # learner_only 모드에서 이보다 긴 침묵은 AI 차례로 본다
    partner_min_speech_s: float = 0.3  # stereo 모드에서 이 이상 상대 음성이 있으면 차례 경계
    stereo_max_gap_s: float = 10.0


@dataclass
class PauseConfig:
    min_pause_s: float = 0.25  # 보고서 5장 기준 (출처 대조는 미확인)
    long_mid_clause_s: float = 0.8
    long_boundary_s: float = 2.0


@dataclass
class DetectConfig:
    repetition_max_span_s: float = 2.0
    repetition_allowlist: list[str] = field(
        default_factory=lambda: [
            "very", "really", "so", "much", "many", "no", "yeah", "yes", "bye",
            "ha", "okay", "never", "more", "again",
        ]
    )
    self_correction_max_distance: int = 4
    self_correction_max_span_s: float = 3.0
    code_switch_min_ko: float = 0.6
    extra_help_phrases: list[str] = field(default_factory=list)


@dataclass
class MetricsConfig:
    low_data_speaking_s: float = 30.0


@dataclass
class CardsConfig:
    max_selected_per_day: int = 5
    max_new_per_day: int = 5  # 설계 4-4: 보통 1~3장, 녹음을 정리하는 날 최대 5장
    usual_new_per_day: int = 3  # 보통 범위의 위쪽 (1~이 값). 브리핑 문구용이고 상한은 max_new_per_day
    max_chunks_per_item: int = 2
    chunk_max_words: int = 8
    export_days: int = 14
    export_max: int = 15


@dataclass
class ReviewConfig:
    """3단계 복습 일정 (docs/daily-schedule-design.md 4장). 수치는 모두 설계 판단."""

    intervals_d: list[int] = field(default_factory=lambda: [1, 3, 7, 14, 30])
    tolerance_d: list[int] = field(default_factory=lambda: [1, 2, 3, 7, 15])
    max_reviews_per_session: int = 8
    early_credit_ratio: float = 0.5  # 경과일이 간격의 이 비율 미만이면 이른 복습은 기록만
    leech_lapses: int = 3  # 누적 실패가 이 이상이면 문제 카드
    leech_hint_streak: int = 3  # 최근 복습 결과가 이만큼 연속 힌트면 문제 카드 (0 = 끔)
    shorten_below: float = 0.70
    lengthen_above: float = 0.95
    adjust_min_reviews: int = 10
    lengthen_min_reviews: int = 20
    plan_days: int = 7  # 기억용 축약본: 밀린 카드 + 앞으로 이 일수까지 예정 (설계 7-1)
    plan_max_rows: int = 30
    forecast_days: int = 14


@dataclass
class SyncConfig:
    backup_dir: str = ""  # 빈 값 = <데이터 폴더>/backup


@dataclass
class Config:
    transcribe: TranscribeConfig = field(default_factory=TranscribeConfig)
    segment: SegmentConfig = field(default_factory=SegmentConfig)
    pause: PauseConfig = field(default_factory=PauseConfig)
    detect: DetectConfig = field(default_factory=DetectConfig)
    metrics: MetricsConfig = field(default_factory=MetricsConfig)
    cards: CardsConfig = field(default_factory=CardsConfig)
    review: ReviewConfig = field(default_factory=ReviewConfig)
    sync: SyncConfig = field(default_factory=SyncConfig)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _merge(obj: Any, data: dict[str, Any], path: str = "") -> None:
    names = {f.name for f in fields(obj)}
    for key, value in data.items():
        if key not in names:
            raise ValueError(f"알 수 없는 설정 항목: {path}{key}")
        current = getattr(obj, key)
        if is_dataclass(current):
            if not isinstance(value, dict):
                raise ValueError(f"{path}{key} 는 표(table)여야 합니다")
            _merge(current, value, f"{path}{key}.")
        else:
            setattr(obj, key, value)


def home_dir() -> Path:
    return Path(os.environ.get("SMALLTALK_HOME", Path.home() / ".smalltalk"))


def load_config(path: Path | None = None) -> Config:
    cfg = Config()
    p = path or home_dir() / "config.toml"
    if p.exists():
        with open(p, "rb") as f:
            _merge(cfg, tomllib.load(f))
    elif path is not None:
        raise FileNotFoundError(path)
    return cfg


def to_toml(d: dict[str, Any]) -> str:
    """config 출력용 간단한 TOML 직렬화(문자열·숫자·불리언·목록만)."""

    def val(v: Any) -> str:
        if isinstance(v, bool):
            return "true" if v else "false"
        if isinstance(v, (int, float)):
            return repr(v)
        if isinstance(v, list):
            return "[" + ", ".join(val(x) for x in v) + "]"
        s = str(v).replace("\\", "\\\\").replace('"', '\\"')
        return f'"{s}"'

    out = []
    for section, values in d.items():
        out.append(f"[{section}]")
        out.extend(f"{k} = {val(v)}" for k, v in values.items())
        out.append("")
    return "\n".join(out)
