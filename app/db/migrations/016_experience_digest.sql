-- 경험 상세 「한눈에」 요약. 카드 글(가린 글)만 AI 에 보내고, 카드가 바뀌면(card_hash) 다시 만들 수 있게 표시만 한다.
CREATE TABLE experience_digests (
  experience_id INTEGER PRIMARY KEY REFERENCES experiences(id) ON DELETE CASCADE,
  card_hash TEXT NOT NULL,
  result_json TEXT NOT NULL,
  created_at TEXT NOT NULL DEFAULT (datetime('now'))
);
