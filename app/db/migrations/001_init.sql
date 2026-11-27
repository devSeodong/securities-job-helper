-- 001: 첫 스키마. 노션 「데이터 모델 (SQLite)」 페이지와 같은 구조.

-- 자료 ---------------------------------------------------------------
CREATE TABLE source_files (
  id INTEGER PRIMARY KEY,
  path TEXT NOT NULL UNIQUE,
  sha256 TEXT NOT NULL,
  size INTEGER NOT NULL,
  mtime REAL NOT NULL,
  kind TEXT NOT NULL CHECK (kind IN ('pdf','docx','hwpx','hwp','image','etc')),
  status TEXT NOT NULL DEFAULT 'new' CHECK (status IN ('new','read','ocr_check','error')),
  dup_of_id INTEGER REFERENCES source_files(id),
  read_at TEXT
);
CREATE INDEX idx_source_files_sha ON source_files(sha256);

CREATE TABLE chunks (
  id INTEGER PRIMARY KEY,
  file_id INTEGER NOT NULL REFERENCES source_files(id) ON DELETE CASCADE,
  page INTEGER,
  para_idx INTEGER,
  text_clean TEXT NOT NULL,
  tokens INTEGER NOT NULL DEFAULT 0,
  is_table INTEGER NOT NULL DEFAULT 0,
  masked INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX idx_chunks_file ON chunks(file_id);

CREATE TABLE profile_fields (
  id INTEGER PRIMARY KEY,
  key TEXT NOT NULL,
  value TEXT,
  source_chunk_id INTEGER REFERENCES chunks(id) ON DELETE SET NULL,
  status TEXT NOT NULL DEFAULT 'ok' CHECK (status IN ('ok','conflict','ocr_check','confirmed')),
  confirmed_value TEXT
);
CREATE INDEX idx_profile_fields_key ON profile_fields(key);

CREATE TABLE experiences (
  id INTEGER PRIMARY KEY,
  title TEXT NOT NULL,
  period TEXT,
  situation TEXT,
  role TEXT,
  criteria TEXT,
  action TEXT,
  result TEXT,
  metrics TEXT,
  tags_json TEXT NOT NULL DEFAULT '[]',
  missing_json TEXT NOT NULL DEFAULT '[]',
  card_text TEXT,
  card_tokens INTEGER NOT NULL DEFAULT 0,
  input_hash TEXT,
  updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE experience_evidence (
  experience_id INTEGER NOT NULL REFERENCES experiences(id) ON DELETE CASCADE,
  chunk_id INTEGER NOT NULL REFERENCES chunks(id) ON DELETE CASCADE,
  PRIMARY KEY (experience_id, chunk_id)
);

-- 경험 카드 검색 (질문마다 카드 2~3개만 고르기 위함)
CREATE VIRTUAL TABLE experiences_fts USING fts5(
  title, card_text, tags, content='', tokenize='unicode61'
);

-- 질문 ---------------------------------------------------------------
CREATE TABLE questions (
  id INTEGER PRIMARY KEY,
  origin TEXT NOT NULL CHECK (origin IN ('experience','essay','review')),
  origin_id INTEGER NOT NULL,
  text TEXT NOT NULL,
  reason TEXT,
  step TEXT CHECK (step IN ('did','why','result','evidence')),
  priority INTEGER NOT NULL DEFAULT 0,
  status TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open','answered','unknown','later')),
  answer TEXT,
  answered_at TEXT
);
CREATE INDEX idx_questions_status ON questions(status, priority DESC);

-- 공고 ---------------------------------------------------------------
CREATE TABLE postings (
  id INTEGER PRIMARY KEY,
  company TEXT NOT NULL,
  title TEXT NOT NULL,
  job_family TEXT,
  employment_type TEXT,
  deadline_at TEXT,
  canonical_url TEXT,
  submit_method TEXT CHECK (submit_method IN ('web','hwp','hwpx','docx','email')),
  body_hash TEXT,
  status TEXT NOT NULL DEFAULT 'new'
    CHECK (status IN ('new','interest','writing','reviewing','submitted','result')),
  fit_score REAL,
  dup_group_key TEXT,
  changed_at TEXT,
  fetched_at TEXT
);
CREATE INDEX idx_postings_deadline ON postings(deadline_at);
CREATE INDEX idx_postings_dup ON postings(dup_group_key);

CREATE TABLE posting_sources (
  posting_id INTEGER NOT NULL REFERENCES postings(id) ON DELETE CASCADE,
  source TEXT NOT NULL,
  url TEXT NOT NULL,
  fetched_at TEXT,
  PRIMARY KEY (posting_id, source, url)
);

CREATE TABLE requirement_cards (
  posting_id INTEGER PRIMARY KEY REFERENCES postings(id) ON DELETE CASCADE,
  body_hash TEXT NOT NULL,
  card_json TEXT NOT NULL,
  tokens INTEGER NOT NULL DEFAULT 0,
  model TEXT,
  created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE essay_questions (
  id INTEGER PRIMARY KEY,
  posting_id INTEGER NOT NULL REFERENCES postings(id) ON DELETE CASCADE,
  no INTEGER NOT NULL,
  text TEXT NOT NULL,
  char_limit INTEGER
);

CREATE TABLE essay_answers (
  id INTEGER PRIMARY KEY,
  essay_question_id INTEGER NOT NULL REFERENCES essay_questions(id) ON DELETE CASCADE,
  version INTEGER NOT NULL,
  text TEXT NOT NULL,
  char_count INTEGER NOT NULL,
  experience_ids_json TEXT NOT NULL DEFAULT '[]',
  created_at TEXT NOT NULL DEFAULT (datetime('now')),
  UNIQUE (essay_question_id, version)
);

-- 검토 ---------------------------------------------------------------
CREATE TABLE reviews (
  id INTEGER PRIMARY KEY,
  essay_answer_id INTEGER NOT NULL REFERENCES essay_answers(id) ON DELETE CASCADE,
  mode TEXT NOT NULL CHECK (mode IN ('quick','panel15')),
  config_hash TEXT,
  input_hash TEXT,
  status TEXT NOT NULL DEFAULT 'queued'
    CHECK (status IN ('queued','running','paused','done','failed')),
  cost_krw REAL,          -- API 과금일 때만. 구독 로그인이면 NULL
  started_at TEXT,
  finished_at TEXT
);

-- 라이브 다시 보기용이라 삭제하지 않는다.
CREATE TABLE review_events (
  id INTEGER PRIMARY KEY,
  review_id INTEGER NOT NULL REFERENCES reviews(id),
  seq INTEGER NOT NULL,
  round INTEGER NOT NULL CHECK (round BETWEEN 1 AND 4),
  model TEXT,
  role TEXT,
  kind TEXT NOT NULL CHECK (kind IN ('raise','rebut','counter','verdict','system','typing')),
  issue_id INTEGER,
  text TEXT,
  quote TEXT,
  created_at TEXT NOT NULL DEFAULT (datetime('now')),
  UNIQUE (review_id, seq)
);

CREATE TABLE review_issues (
  id INTEGER PRIMARY KEY,
  review_id INTEGER NOT NULL REFERENCES reviews(id) ON DELETE CASCADE,
  title TEXT NOT NULL,
  severity TEXT,
  raised_by_json TEXT NOT NULL DEFAULT '[]',
  rebutted_by_json TEXT NOT NULL DEFAULT '[]',
  status TEXT CHECK (status IN ('kept','partly','resolved')),
  suggestion_before TEXT,
  suggestion_after TEXT,
  question_id INTEGER REFERENCES questions(id),
  interview_q_json TEXT NOT NULL DEFAULT '[]'
);

-- 양식 ---------------------------------------------------------------
CREATE TABLE forms (
  id INTEGER PRIMARY KEY,
  posting_id INTEGER NOT NULL REFERENCES postings(id) ON DELETE CASCADE,
  file_path TEXT,
  format TEXT NOT NULL CHECK (format IN ('hwp','hwpx','docx','web')),
  form_hash TEXT,
  mapping_json TEXT NOT NULL DEFAULT '{}'
);

CREATE TABLE fill_runs (
  id INTEGER PRIMARY KEY,
  form_id INTEGER NOT NULL REFERENCES forms(id) ON DELETE CASCADE,
  status TEXT NOT NULL DEFAULT 'running' CHECK (status IN ('running','paused','stopped','done')),
  step INTEGER NOT NULL DEFAULT 0,
  total INTEGER NOT NULL DEFAULT 0,
  paused_reason TEXT,
  output_path TEXT,
  check_json TEXT,
  started_at TEXT NOT NULL DEFAULT (datetime('now'))
);

-- AI·설정 -------------------------------------------------------------
CREATE TABLE llm_calls (
  id INTEGER PRIMARY KEY,
  purpose TEXT NOT NULL,
  provider TEXT NOT NULL,
  model TEXT NOT NULL,
  input_tokens INTEGER NOT NULL DEFAULT 0,
  output_tokens INTEGER NOT NULL DEFAULT 0,
  cached_tokens INTEGER NOT NULL DEFAULT 0,
  cost_krw REAL,
  cache_key TEXT,
  review_id INTEGER REFERENCES reviews(id),
  created_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX idx_llm_calls_created ON llm_calls(created_at);

CREATE TABLE llm_cache (
  cache_key TEXT PRIMARY KEY,
  response_json TEXT NOT NULL,
  created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE settings (
  key TEXT PRIMARY KEY,
  value_json TEXT NOT NULL
);
