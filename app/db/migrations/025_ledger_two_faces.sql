-- 장부 v4 「한 경험, 두 얼굴」: 경험 하나가 이력서 줄 여러 개(참가·수상·교육·기술 …)를 가진다.
-- main = 경험의 대표 줄(내 경험 분류·이야기 줄). 예전 규칙(022, 경험 하나엔 줄 하나)의 그 줄이 대표 줄이다.
-- story_done = 경험 정리(두 번째 읽기)를 마친 문단. 이력서 정리(첫 번째 읽기)는 para_verdicts 가 있는지로 안다.
ALTER TABLE resume_items ADD COLUMN main INTEGER NOT NULL DEFAULT 0;
UPDATE resume_items SET main = 1 WHERE exp_id IS NOT NULL;
ALTER TABLE para_verdicts ADD COLUMN story_done INTEGER NOT NULL DEFAULT 0;
UPDATE para_verdicts SET story_done = 1 WHERE experience_id IS NOT NULL OR verdict != 'evidence';
