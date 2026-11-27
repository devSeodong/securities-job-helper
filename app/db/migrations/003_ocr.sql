-- 003: 글자 인식(OCR).

-- OCR 로 읽은 문단, 그리고 확실하지 않은 줄이 섞인 문단 (화면에서 확인 요청)
ALTER TABLE chunks ADD COLUMN ocr INTEGER NOT NULL DEFAULT 0;
ALTER TABLE chunks ADD COLUMN ocr_low_conf INTEGER NOT NULL DEFAULT 0;

-- 같은 이미지는 다시 읽지 않는다. 이미지 sha256 + 엔진(언어)별로 줄 목록을 저장.
CREATE TABLE ocr_cache (
  sha256 TEXT NOT NULL,
  engine TEXT NOT NULL,
  lines_json TEXT NOT NULL,
  created_at TEXT NOT NULL DEFAULT (datetime('now')),
  PRIMARY KEY (sha256, engine)
);
