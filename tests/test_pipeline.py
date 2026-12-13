import json
import os
from pathlib import Path

import pytest
from dsl import build

from smalltalk import cli
from smalltalk.config import Config
from smalltalk.db import connect
from smalltalk.pipeline import DuplicateAudio, analyze, ingest
from smalltalk.transcribe.json_backend import JsonTranscriber

TEXT = ("Hi. I went to the |1.0| park yesterday. it's it's um really nice. "
        "How do you say 산책 in English? I go I went there with my 친구.")


@pytest.fixture
def files(tmp_path):
    audio = tmp_path / "chat.m4a"
    audio.write_bytes(b"fake audio")
    tj = tmp_path / "chat.json"
    tj.write_text(json.dumps(build(TEXT).to_dict(), ensure_ascii=False), encoding="utf-8")
    return audio, tj


def test_migration_on_empty_db(tmp_path):
    conn = connect(tmp_path / "a.db")
    assert conn.execute("PRAGMA user_version").fetchone()[0] == 4
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"session", "transcript", "utterance", "stuck_event", "metric_snapshot"} <= tables
    connect(tmp_path / "a.db")  # 두 번 열어도 문제없다


def test_ingest_and_store(tmp_path, files):
    audio, tj = files
    conn = connect(tmp_path / "a.db")
    sid = ingest(conn, audio, JsonTranscriber(tj), Config(), partner="ChatGPT")
    types = {r[0] for r in conn.execute("SELECT type FROM stuck_event WHERE session_id=?", (sid,))}
    assert types == {"long_pause", "repetition", "self_correction", "code_switch", "help_request"}
    texts = [r[0] for r in conn.execute("SELECT text FROM utterance ORDER BY idx")]
    assert "산책" in texts[3]  # 한글이 그대로 저장된다
    m = conn.execute("SELECT * FROM metric_snapshot WHERE session_id=?", (sid,)).fetchone()
    assert m["speech_rate_spm"] > 0 and m["reuse_rate"] is None
    assert json.loads(m["params_json"])["pause_source"] == "vad"
    with pytest.raises(DuplicateAudio):
        ingest(conn, audio, JsonTranscriber(tj), Config())


def test_reanalysis_keeps_reviewed_events(tmp_path, files):
    audio, tj = files
    conn = connect(tmp_path / "a.db")
    sid = ingest(conn, audio, JsonTranscriber(tj), Config())
    rep = conn.execute("SELECT id FROM stuck_event WHERE type='repetition'").fetchone()[0]
    conn.execute("UPDATE stuck_event SET status='selected' WHERE id=?", (rep,))
    conn.commit()
    utt_ids = [r[0] for r in conn.execute("SELECT id FROM utterance ORDER BY idx")]
    cfg = Config()
    cfg.pause.long_mid_clause_s = 5.0  # 긴 휴지 후보가 사라지게
    analyze(conn, sid, cfg)
    assert conn.execute("SELECT status FROM stuck_event WHERE id=?", (rep,)).fetchone()[0] == "selected"
    assert [r[0] for r in conn.execute("SELECT id FROM utterance ORDER BY idx")] == utt_ids
    assert conn.execute("SELECT COUNT(*) FROM stuck_event WHERE type='long_pause'").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM stuck_event WHERE type='repetition'").fetchone()[0] == 1


def test_cli_end_to_end(tmp_path, files, capsys, monkeypatch):
    audio, tj = files
    monkeypatch.setenv("SMALLTALK_HOME", str(tmp_path / "home"))
    assert cli.main(["ingest", str(audio), "--transcript-json", str(tj),
                     "--date", "2026-12-13T10:00:00"]) == 0
    out = capsys.readouterr().out
    assert "발화 속도" in out and "{rep}" in out and "[1.0s]" in out
    assert cli.main(["ingest", str(audio), "--transcript-json", str(tj)]) == 1
    assert cli.main(["report", "1", "--pauses"]) == 0
    assert "절 중간" in capsys.readouterr().out
    assert cli.main(["report", "1", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["metrics"]["params"]["clause_method"] == "punct+marker.v1"
    assert cli.main(["analyze", "--all"]) == 0
    assert cli.main(["sessions"]) == 0
    assert "2026-12-13T10:00:00" in capsys.readouterr().out
    assert cli.main(["config"]) == 0
    assert "min_pause_s = 0.25" in capsys.readouterr().out
    assert (tmp_path / "home" / "smalltalk.db").exists()


def test_config_override(tmp_path):
    from smalltalk.config import load_config

    p = tmp_path / "c.toml"
    p.write_text("[pause]\nlong_mid_clause_s = 1.2\n", encoding="utf-8")
    assert load_config(p).pause.long_mid_clause_s == 1.2
    p.write_text("[pause]\nnope = 1\n", encoding="utf-8")
    with pytest.raises(ValueError):
        load_config(p)


@pytest.mark.model
@pytest.mark.skipif(not os.environ.get("SMALLTALK_MODEL_TESTS"), reason="실제 모델 테스트")
def test_faster_whisper_real_audio():
    from smalltalk.config import TranscribeConfig
    from smalltalk.transcribe.faster_whisper_backend import FasterWhisperTranscriber

    sample = Path(os.environ.get("SMALLTALK_SAMPLE", "tests/fixtures/sample.wav"))
    if not sample.exists():
        pytest.skip("샘플 녹음 없음")
    raw = FasterWhisperTranscriber(TranscribeConfig(model="tiny")).transcribe(
        sample, "learner_only", None)
    assert raw.words and raw.speech_regions


def test_measurement_monologue_keeps_long_pauses():
    from smalltalk.pipeline import analyze_transcript

    raw = build("I went to |3.5| the park.")
    chat = analyze_transcript(raw, "learner_only", Config(), "ai")
    mono = analyze_transcript(raw, "learner_only", Config(), "measurement")
    assert chat.pauses == [] and len({u.turn_idx for u in chat.utterances}) == 2
    assert len(mono.pauses) == 1 and mono.pauses[0].mid_clause


def test_new_recordings(tmp_path, files):
    import time

    from smalltalk.pipeline import new_recordings

    audio, tj = files
    folder = audio.parent
    (folder / "notes.txt").write_text("x")
    conn = connect(tmp_path / "a.db")
    later = time.time() + 60
    assert new_recordings(conn, folder, now=later) == [audio]
    assert new_recordings(conn, folder) == []  # 방금 만든 파일은 쓰는 중일 수 있어 건너뜀
    ingest(conn, audio, JsonTranscriber(tj), Config())
    assert new_recordings(conn, folder, now=later) == []


def test_scan_cli_dry_run(tmp_path, files, capsys, monkeypatch):
    import time

    audio, _ = files
    old = time.time() - 60
    os.utime(audio, (old, old))
    monkeypatch.setenv("SMALLTALK_HOME", str(tmp_path / "home"))
    assert cli.main(["scan", str(audio.parent), "--dry-run"]) == 0
    assert "chat.m4a" in capsys.readouterr().out
    assert cli.main(["scan", str(tmp_path / "nope")]) == 1


def test_default_recordings_dir_korean_first(tmp_path):
    from smalltalk.pipeline import default_recordings_dir

    docs = tmp_path / "Documents"
    (docs / "Sound recordings").mkdir(parents=True)
    assert default_recordings_dir(tmp_path).name == "Sound recordings"
    (docs / "소리 녹음").mkdir()
    assert default_recordings_dir(tmp_path).name == "소리 녹음"
