-- 2단계: 고른 막힌 문장, 덩어리, 카드. ReviewLog, ReuseEvent 는 3~4단계에서 추가한다.

-- 6-2 에는 없는 표. 학습자가 고른 "막힌 문장" 하나 = 교정 작업 단위.
-- stuck_event 는 문장 안의 사건(여러 개)이고, 채팅 출처는 utterance 가 없어서 따로 둔다.
CREATE TABLE stuck_item (
  id INTEGER PRIMARY KEY,
  source TEXT NOT NULL CHECK (source IN ('audio','chat','manual')),
  session_id INTEGER REFERENCES session(id) ON DELETE SET NULL,
  utterance_id INTEGER REFERENCES utterance(id) ON DELETE SET NULL,
  said_on TEXT NOT NULL,
  selected_on TEXT NOT NULL,
  original_text TEXT NOT NULL,
  intended_meaning_ko TEXT,
  retry_text TEXT,
  retry_outcome TEXT CHECK (retry_outcome IN ('said','gave_up')),
  corrected_text TEXT,
  note TEXT,
  status TEXT NOT NULL DEFAULT 'selected'
    CHECK (status IN ('selected','retried','corrected','dropped')),
  created_at TEXT NOT NULL DEFAULT (datetime('now')),
  updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE UNIQUE INDEX stuck_item_utterance ON stuck_item(utterance_id)
  WHERE utterance_id IS NOT NULL;
CREATE INDEX stuck_item_day ON stuck_item(selected_on, status);

CREATE TABLE chunk (
  id INTEGER PRIMARY KEY,
  text TEXT NOT NULL,
  norm_text TEXT NOT NULL UNIQUE,
  is_slot INTEGER NOT NULL CHECK (is_slot IN (0,1)),
  kind TEXT NOT NULL CHECK (kind IN
    ('reaction','time_buying','sentence_frame','topic_shift','other')),
  example TEXT NOT NULL,
  source_item_id INTEGER REFERENCES stuck_item(id) ON DELETE SET NULL,
  created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

-- status 는 6-2 의 전체 값을 미리 넣는다. 2단계는 draft, new, discarded 만 쓴다.
CREATE TABLE card (
  id INTEGER PRIMARY KEY,
  chunk_id INTEGER NOT NULL UNIQUE REFERENCES chunk(id) ON DELETE CASCADE,
  cue_ko TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'draft' CHECK (status IN
    ('draft','new','learning','used_in_conversation','graduated','discarded')),
  approved_on TEXT,
  created_at TEXT NOT NULL DEFAULT (datetime('now')),
  updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX card_status ON card(status, approved_on);
