-- 3단계(일정과 기록): 복습 기록, 카드 일정 캐시, 세션 한 날.
-- 설계: docs/daily-schedule-design.md 7-3

-- card 의 일정 열은 review_log 를 날짜순으로 다시 계산한 결과(캐시)다.
-- step: 1..간격 수, 간격 수 + 1 = 졸업. 초안과 버린 카드는 NULL.
ALTER TABLE card ADD COLUMN step INTEGER;
ALTER TABLE card ADD COLUMN due_on TEXT;
ALTER TABLE card ADD COLUMN last_reviewed_on TEXT;
ALTER TABLE card ADD COLUMN lapses INTEGER NOT NULL DEFAULT 0;

-- 이미 승인된 카드: 1단계, 다음 복습은 승인 다음 날
UPDATE card SET step = 1, due_on = date(approved_on, '+1 day')
  WHERE status = 'new' AND approved_on IS NOT NULL;

CREATE INDEX card_due ON card(due_on) WHERE due_on IS NOT NULL;

-- 입력 값: card_id, reviewed_on, result, source, note.
-- 나머지(단계, 간격, 예정일, 경과, 지연, 시점, 반영 여부)는 다시 계산할 때마다 새로 쓴다.
-- scheduled_interval_d, tolerance_d 는 그때의 설정 값을 함께 남긴다.
CREATE TABLE review_log (
  id INTEGER PRIMARY KEY,
  card_id INTEGER NOT NULL REFERENCES card(id) ON DELETE CASCADE,
  reviewed_on TEXT NOT NULL,
  result TEXT NOT NULL CHECK (result IN ('pass','hint','fail')),
  source TEXT NOT NULL CHECK (source IN ('review','conversation','spot_check')),
  step_before INTEGER,
  step_after INTEGER,
  scheduled_interval_d INTEGER,
  tolerance_d INTEGER,
  due_on TEXT,
  elapsed_d INTEGER,
  late_d INTEGER,
  timing TEXT CHECK (timing IN ('early','on_time','tolerated','deviated')),
  counted INTEGER NOT NULL DEFAULT 1 CHECK (counted IN (0,1)),
  note TEXT,
  created_at TEXT NOT NULL DEFAULT (datetime('now')),
  UNIQUE (card_id, reviewed_on, source)
);
CREATE INDEX review_log_day ON review_log(reviewed_on);

-- 세션을 한 날 (준수율 계산용)
CREATE TABLE practice_day (
  day TEXT PRIMARY KEY,
  kind TEXT NOT NULL DEFAULT 'full' CHECK (kind IN ('full','review_only')),
  review_minutes REAL,
  note TEXT,
  created_at TEXT NOT NULL DEFAULT (datetime('now'))
);
