-- 보고서 6-2 데이터 구조 중 1단계에 필요한 표.
-- Chunk, Card, ReviewLog, ReuseEvent 는 2~4단계에서 마이그레이션으로 추가한다.

CREATE TABLE session (
  id INTEGER PRIMARY KEY,
  started_at TEXT NOT NULL,
  kind TEXT NOT NULL CHECK (kind IN ('ai','human','measurement')),
  partner TEXT,
  audio_path TEXT NOT NULL,
  audio_sha256 TEXT NOT NULL UNIQUE,
  duration_s REAL NOT NULL,
  speaker_mode TEXT NOT NULL CHECK (speaker_mode IN ('learner_only','stereo')),
  learner_channel INTEGER,
  note TEXT,
  created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

-- 6-2 에는 없는 표. 임계값을 바꿔 다시 분석할 수 있도록 전사 원본을 보관한다.
CREATE TABLE transcript (
  session_id INTEGER PRIMARY KEY REFERENCES session(id) ON DELETE CASCADE,
  backend TEXT NOT NULL,
  model TEXT NOT NULL,
  settings_json TEXT NOT NULL,
  raw_json TEXT NOT NULL,
  created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE utterance (
  id INTEGER PRIMARY KEY,
  session_id INTEGER NOT NULL REFERENCES session(id) ON DELETE CASCADE,
  idx INTEGER NOT NULL,
  turn_idx INTEGER NOT NULL,
  speaker TEXT NOT NULL CHECK (speaker IN ('learner','partner','unknown')),
  speaker_source TEXT NOT NULL,
  start_s REAL NOT NULL,
  end_s REAL NOT NULL,
  text TEXT NOT NULL,
  words_json TEXT NOT NULL,
  UNIQUE (session_id, idx)
);

CREATE TABLE stuck_event (
  id INTEGER PRIMARY KEY,
  utterance_id INTEGER NOT NULL REFERENCES utterance(id) ON DELETE CASCADE,
  session_id INTEGER NOT NULL REFERENCES session(id) ON DELETE CASCADE,
  type TEXT NOT NULL CHECK (type IN
    ('long_pause','repetition','self_correction','code_switch','help_request')),
  start_s REAL NOT NULL,
  end_s REAL NOT NULL,
  word_start INTEGER,
  word_end INTEGER,
  severity REAL NOT NULL,
  confidence REAL NOT NULL,
  evidence_json TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'candidate'
    CHECK (status IN ('candidate','selected','dismissed','resolved')),
  intended_meaning_ko TEXT,
  corrected_text TEXT,
  analyzer_version TEXT NOT NULL,
  created_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX stuck_event_session ON stuck_event(session_id, type);

CREATE TABLE metric_snapshot (
  session_id INTEGER PRIMARY KEY REFERENCES session(id) ON DELETE CASCADE,
  computed_at TEXT NOT NULL,
  speaking_time_s REAL NOT NULL,
  words INTEGER NOT NULL,
  syllables INTEGER NOT NULL,
  pruned_syllables INTEGER NOT NULL,
  speech_rate_spm REAL,
  speech_rate_unpruned_spm REAL,
  mid_clause_pause_per_min REAL,
  pause_per_min REAL,
  mean_pause_s REAL,
  repetition_per_min REAL,
  self_correction_per_min REAL,
  filler_per_min REAL,
  stuck_utterances_per_10min REAL,
  reuse_rate REAL,
  low_data INTEGER NOT NULL DEFAULT 0,
  params_json TEXT NOT NULL,
  analyzer_version TEXT NOT NULL
);
