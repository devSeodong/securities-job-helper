-- 011: F-14 양식 채우기. 올린 양식 사본은 데이터 폴더 forms/, 작성본은 outputs/지원서/.
ALTER TABLE forms ADD COLUMN name TEXT;                              -- 올린 파일 이름
ALTER TABLE forms ADD COLUMN fields_json TEXT NOT NULL DEFAULT '[]'; -- 찾은 입력칸
ALTER TABLE forms ADD COLUMN manual_json TEXT NOT NULL DEFAULT '{}'; -- 동생이 직접 넣은 값 {칸 id: 값}
ALTER TABLE forms ADD COLUMN created_at TEXT;
ALTER TABLE fill_runs ADD COLUMN finished_at TEXT;
