-- 006: F-07 공고 직접 추가, F-09 요건 카드.
-- 공고 본문을 남겨 두고(다시 확인할 때 바뀐 곳 비교), 어떻게 넣었는지 적는다.
ALTER TABLE postings ADD COLUMN body_text TEXT;
ALTER TABLE postings ADD COLUMN added_by TEXT;          -- 'url' | 'paste'
ALTER TABLE postings ADD COLUMN ocr_used INTEGER NOT NULL DEFAULT 0;  -- 공고 이미지를 글자 인식으로 읽었는지
ALTER TABLE postings ADD COLUMN card_error TEXT;        -- 요건 카드를 못 만든 이유 (AI 미연결 등)
ALTER TABLE postings ADD COLUMN created_at TEXT;
CREATE UNIQUE INDEX idx_postings_url ON postings(canonical_url) WHERE canonical_url IS NOT NULL;
ALTER TABLE essay_questions ADD COLUMN source TEXT NOT NULL DEFAULT 'card';   -- 'card'(요건 카드) | 'paste'(동생이 붙여 넣음)
