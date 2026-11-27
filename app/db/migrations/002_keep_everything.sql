-- 002: 누락 0 원칙. 정제는 지우지 않고 표시만 한다.

-- AI 에 보내지 않는 문단의 사유. NULL 이면 보낸다.
-- boilerplate(안내문) | duplicate(같은 파일 안 반복) | user(동생이 뺌)
ALTER TABLE chunks ADD COLUMN excluded TEXT;
-- 동생이 직접 다시 넣은 문단은 규칙이 다시 빼지 않는다.
ALTER TABLE chunks ADD COLUMN user_included INTEGER NOT NULL DEFAULT 0;
-- 문단 내용 해시(가리기 전 원문). 증분 갱신 때 바뀐 문단만 고르는 데 쓴다.
ALTER TABLE chunks ADD COLUMN text_hash TEXT;

-- 파일 전체를 정제 없이 보내는 스위치
ALTER TABLE source_files ADD COLUMN send_raw INTEGER NOT NULL DEFAULT 0;
-- 사본 글자 수와 AI 로 보낼 글자 수 (정제 전후 비교)
ALTER TABLE source_files ADD COLUMN raw_chars INTEGER NOT NULL DEFAULT 0;
ALTER TABLE source_files ADD COLUMN sent_chars INTEGER NOT NULL DEFAULT 0;
-- 추출 방식: text | ocr
ALTER TABLE source_files ADD COLUMN extract_method TEXT;

-- 텍스트 사본: 스크립트가 옮긴 원문 전체(가리기 전). 내 PC 에만 있고 AI 로 나가지 않는다.
CREATE TABLE source_texts (
  file_id INTEGER PRIMARY KEY REFERENCES source_files(id) ON DELETE CASCADE,
  text TEXT NOT NULL,
  created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE INDEX idx_chunks_hash ON chunks(text_hash);
