-- 문항 「마무리했어요」 체크. done_version: 체크할 때의 최신 버전(그 뒤 고치면 「마무리 뒤 고침」)
ALTER TABLE essay_questions ADD COLUMN done_at TEXT;
ALTER TABLE essay_questions ADD COLUMN done_version INTEGER;
