-- 008: F-11 빠른 검토. 점수·요약·꼬리 질문은 reviews.result_json, 지적은 review_issues 한 줄씩.
ALTER TABLE reviews ADD COLUMN result_json TEXT;
ALTER TABLE reviews ADD COLUMN model TEXT;
ALTER TABLE reviews ADD COLUMN error TEXT;
ALTER TABLE review_issues ADD COLUMN kind TEXT;        -- fit·specific·job·structure·fact·style
ALTER TABLE review_issues ADD COLUMN detail TEXT;      -- 무엇이 문제인지
ALTER TABLE review_issues ADD COLUMN applied_version INTEGER;   -- 고친 문장을 넣어 만든 버전
