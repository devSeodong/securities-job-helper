-- 회사 분석(SWOT): 회사마다 하나. 최신화하거나 동생이 고치면 앞 글은 기록에 남긴다
CREATE TABLE company_swot (
  id INTEGER PRIMARY KEY,
  company TEXT NOT NULL,
  norm TEXT NOT NULL UNIQUE,
  md TEXT NOT NULL DEFAULT '',
  data_json TEXT,
  sources_json TEXT,
  ai_at TEXT,
  edited_at TEXT,
  created_at TEXT DEFAULT (datetime('now'))
);
CREATE TABLE company_swot_history (
  id INTEGER PRIMARY KEY,
  swot_id INTEGER NOT NULL,
  md TEXT NOT NULL,
  kind TEXT NOT NULL DEFAULT 'ai',
  created_at TEXT DEFAULT (datetime('now'))
);
CREATE INDEX company_swot_history_swot ON company_swot_history(swot_id, id);
