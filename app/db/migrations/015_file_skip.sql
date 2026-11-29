-- 동생이 통째로 뺀 파일. AI 에 안 보내고, 이 파일에서만 나온 경험 카드는 숨긴다(status='removed'). 다시 넣으면 돌아온다.
ALTER TABLE source_files ADD COLUMN skip INTEGER NOT NULL DEFAULT 0;
