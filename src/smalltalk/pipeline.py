"""전사 → 분할 → 휴지 → 탐지 → 지표 → 저장."""

from __future__ import annotations

import hashlib
import json
import sqlite3
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path

from . import ANALYZER_VERSION
from .config import Config
from .detect import detect_all
from .metrics import Metrics, compute_metrics
from .models import RawTranscript, StuckEvent, Utterance
from .pauses import CLAUSE_METHOD, find_pauses, turn_spans, utterance_last_words
from .segment import segment
from .transcribe.base import Transcriber


@dataclass
class Analysis:
    utterances: list[Utterance]
    pauses: list
    events: list[StuckEvent]
    metrics: Metrics
    pause_source: str


def analyze_transcript(raw: RawTranscript, speaker_mode: str, cfg: Config,
                       kind: str = "ai") -> Analysis:
    utts = segment(raw, speaker_mode, cfg.segment, monologue=(kind == "measurement"))
    pauses, source = find_pauses(raw.words, turn_spans(utts), utterance_last_words(utts),
                                 raw.speech_regions, cfg.pause)
    events = detect_all(utts, pauses, raw.language_spans, cfg.detect, cfg.pause)
    metrics = compute_metrics(utts, pauses, events, raw.duration_s, cfg.metrics)
    return Analysis(utts, pauses, events, metrics, source)


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


class DuplicateAudio(Exception):
    def __init__(self, session_id: int):
        super().__init__(session_id)
        self.session_id = session_id


def ingest(conn: sqlite3.Connection, audio: Path, transcriber: Transcriber, cfg: Config, *,
           kind: str = "ai", partner: str | None = None, started_at: str | None = None,
           speaker_mode: str = "learner_only", learner_channel: int | None = None,
           note: str | None = None, force: bool = False) -> int:
    audio = audio.resolve()
    digest = sha256(audio)
    row = conn.execute("SELECT id FROM session WHERE audio_sha256 = ?", (digest,)).fetchone()
    if row and not force:
        raise DuplicateAudio(row["id"])
    raw = transcriber.transcribe(audio, speaker_mode, learner_channel)
    if started_at is None:
        started_at = datetime.fromtimestamp(audio.stat().st_mtime).isoformat(timespec="seconds")
    with conn:
        if row:
            conn.execute("DELETE FROM session WHERE id = ?", (row["id"],))
        cur = conn.execute(
            "INSERT INTO session (started_at, kind, partner, audio_path, audio_sha256, duration_s,"
            " speaker_mode, learner_channel, note) VALUES (?,?,?,?,?,?,?,?,?)",
            (started_at, kind, partner, str(audio), digest, raw.duration_s, speaker_mode,
             learner_channel, note),
        )
        sid = cur.lastrowid
        conn.execute(
            "INSERT INTO transcript (session_id, backend, model, settings_json, raw_json)"
            " VALUES (?,?,?,?,?)",
            (sid, raw.backend, raw.model, json.dumps(raw.settings, ensure_ascii=False),
             json.dumps(raw.to_dict(), ensure_ascii=False)),
        )
    analyze(conn, sid, cfg)
    return sid


def load_raw(conn: sqlite3.Connection, sid: int) -> tuple[RawTranscript, str, str]:
    row = conn.execute(
        "SELECT t.raw_json, s.speaker_mode, s.kind FROM transcript t JOIN session s ON s.id = t.session_id"
        " WHERE t.session_id = ?", (sid,)).fetchone()
    if row is None:
        raise KeyError(sid)
    return (RawTranscript.from_dict(json.loads(row["raw_json"])), row["speaker_mode"],
            row["kind"])


def analyze(conn: sqlite3.Connection, sid: int, cfg: Config) -> Analysis:
    """저장된 전사로 다시 분석한다.

    사용자가 이미 고른(상태가 candidate 가 아닌) 막힘이 있으면 발화를 고정하고
    겹치지 않는 새 후보만 더한다.
    """
    raw, mode, kind = load_raw(conn, sid)
    result = analyze_transcript(raw, mode, cfg, kind)
    reviewed = conn.execute(
        "SELECT COUNT(*) FROM stuck_event WHERE session_id = ? AND status != 'candidate'",
        (sid,)).fetchone()[0] or conn.execute(
        "SELECT COUNT(*) FROM stuck_item WHERE session_id = ? AND status != 'dropped'",
        (sid,)).fetchone()[0]
    with conn:
        conn.execute("DELETE FROM stuck_event WHERE session_id = ? AND status = 'candidate'", (sid,))
        if not reviewed:
            conn.execute("DELETE FROM utterance WHERE session_id = ?", (sid,))
            for u in result.utterances:
                conn.execute(
                    "INSERT INTO utterance (session_id, idx, turn_idx, speaker, speaker_source,"
                    " start_s, end_s, text, words_json) VALUES (?,?,?,?,?,?,?,?,?)",
                    (sid, u.idx, u.turn_idx, u.speaker, u.speaker_source, u.start_s, u.end_s,
                     u.text, json.dumps([asdict(w) for w in u.words], ensure_ascii=False)),
                )
        utt_ids = {r["idx"]: r["id"] for r in conn.execute(
            "SELECT id, idx FROM utterance WHERE session_id = ?", (sid,))}
        kept = conn.execute(
            "SELECT type, start_s, end_s FROM stuck_event WHERE session_id = ?", (sid,)).fetchall()
        for e in result.events:
            if e.utterance_idx not in utt_ids:
                continue
            if any(k["type"] == e.type and k["start_s"] < e.end_s and e.start_s < k["end_s"]
                   for k in kept):
                continue
            conn.execute(
                "INSERT INTO stuck_event (utterance_id, session_id, type, start_s, end_s,"
                " word_start, word_end, severity, confidence, evidence_json, analyzer_version)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (utt_ids[e.utterance_idx], sid, e.type, e.start_s, e.end_s, e.word_start,
                 e.word_end, e.severity, e.confidence,
                 json.dumps(e.evidence, ensure_ascii=False), ANALYZER_VERSION),
            )
        m = result.metrics.to_dict()
        params = {"config": cfg.to_dict(), "pause_source": result.pause_source,
                  "clause_method": CLAUSE_METHOD, "syllable_method": "rules+overrides.v1",
                  "speech_rate": "pruned syllables / learner English speaking minutes"}
        cols = list(m.keys())
        conn.execute("DELETE FROM metric_snapshot WHERE session_id = ?", (sid,))
        conn.execute(
            f"INSERT INTO metric_snapshot (session_id, computed_at, {', '.join(cols)},"
            " params_json, analyzer_version) VALUES (?, ?, "
            + ", ".join("?" for _ in cols) + ", ?, ?)",
            (sid, datetime.now(timezone.utc).isoformat(timespec="seconds"),
             *[int(v) if isinstance(v, bool) else v for v in m.values()],
             json.dumps(params, ensure_ascii=False), ANALYZER_VERSION),
        )
    return result


AUDIO_EXTS = {".m4a", ".mp3", ".wav", ".wma", ".flac", ".aac", ".ogg", ".opus", ".webm"}


RECORDER_FOLDERS = ("소리 녹음", "Sound recordings")  # 한국어 / 영어 Windows


def default_recordings_dir(home: Path | None = None) -> Path:
    """Windows 녹음기의 저장 폴더 (위치 변경 불가, 이름은 Windows 언어를 따른다)."""
    docs = (home or Path.home()) / "Documents"
    for name in RECORDER_FOLDERS:
        if (docs / name).is_dir():
            return docs / name
    return docs / RECORDER_FOLDERS[0]


def new_recordings(conn: sqlite3.Connection, folder: Path, min_age_s: float = 10.0,
                   now: float | None = None) -> list[Path]:
    """아직 저장하지 않은 녹음 파일. 쓰는 중일 수 있는 아주 최근 파일은 건너뛴다."""
    import time

    now = time.time() if now is None else now
    known = {r[0] for r in conn.execute("SELECT audio_sha256 FROM session")}
    out = []
    for p in sorted(folder.iterdir(), key=lambda p: p.stat().st_mtime):
        if not p.is_file() or p.suffix.lower() not in AUDIO_EXTS:
            continue
        if now - p.stat().st_mtime < min_age_s:
            continue
        if sha256(p) not in known:
            out.append(p)
    return out
