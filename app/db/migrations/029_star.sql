-- 즐겨찾기 ⭐: 이력서 줄·경험 카드. 지원서·양식에 넣을 줄이 모자라면 ⭐ 줄부터(자소서 추천·AI 초안엔 안 씀)
ALTER TABLE resume_items ADD COLUMN star INTEGER NOT NULL DEFAULT 0;
ALTER TABLE experiences ADD COLUMN star INTEGER NOT NULL DEFAULT 0;
