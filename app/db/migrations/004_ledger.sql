-- 004: 경험 장부. 모든 문단을 「경험 N의 근거」 또는 「경험 아님(사유)」로 분류한다.
-- 문단은 다시 읽으면 chunk id 가 바뀌므로 내용 해시(text_hash)로 묶는다.

-- 문단별 판정. text_hash 하나에 한 줄. 같은 문단이 여러 파일에 있어도 한 번만 묻는다.
CREATE TABLE para_verdicts (
  text_hash TEXT PRIMARY KEY,
  verdict TEXT NOT NULL CHECK (verdict IN ('evidence', 'none', 'unclassified')),
  experience_id INTEGER REFERENCES experiences(id) ON DELETE SET NULL,
  reason TEXT,
  provider TEXT,
  tries INTEGER NOT NULL DEFAULT 0,
  updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX idx_para_verdicts_exp ON para_verdicts(experience_id);

-- 경험 ↔ 근거 문단 (여러 문단, 여러 파일)
CREATE TABLE experience_sources (
  experience_id INTEGER NOT NULL REFERENCES experiences(id) ON DELETE CASCADE,
  text_hash TEXT NOT NULL,
  PRIMARY KEY (experience_id, text_hash)
);

-- 같은 경험인데 파일마다 내용이 다를 때 (동생이 고른다)
CREATE TABLE experience_conflicts (
  id INTEGER PRIMARY KEY,
  experience_id INTEGER NOT NULL REFERENCES experiences(id) ON DELETE CASCADE,
  field TEXT NOT NULL,
  old_value TEXT,
  new_value TEXT,
  text_hash TEXT,
  status TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'kept', 'replaced')),
  created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

-- 경험 카드에 상태: 근거 파일이 모두 사라진 경험도 지우지 않고 표시만 한다
ALTER TABLE experiences ADD COLUMN status TEXT NOT NULL DEFAULT 'ok';
ALTER TABLE experiences ADD COLUMN created_at TEXT;
