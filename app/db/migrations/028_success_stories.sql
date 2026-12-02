-- 합격 수기: 동생이 크롬에서 연 글 한 건을 확장으로 저장(카페 자동 수집은 안 함). 남의 경험이라 장부에는 안 넣는다
CREATE TABLE success_stories (
  id INTEGER PRIMARY KEY,
  url TEXT NOT NULL,
  title TEXT NOT NULL DEFAULT '',
  company TEXT NOT NULL DEFAULT '',
  body TEXT NOT NULL DEFAULT '',
  files_json TEXT NOT NULL DEFAULT '[]',
  ocr_used INTEGER NOT NULL DEFAULT 0,
  created_at TEXT DEFAULT (datetime('now')),
  updated_at TEXT
);
CREATE UNIQUE INDEX success_stories_url ON success_stories(url);
