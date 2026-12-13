-- 설계 11장: 내가 한 말을 다듬어 카드로 넣기.
-- stuck: 막힌 문장 (다시 말하기 기록이 있어야 교정문 저장), own: 내 문장 (다시 말하기 선택).
-- 이미 있는 항목은 모두 막힌 문장이다.
ALTER TABLE stuck_item ADD COLUMN kind TEXT NOT NULL DEFAULT 'stuck'
  CHECK (kind IN ('stuck','own'));
