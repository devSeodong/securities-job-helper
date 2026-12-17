-- 값별 근거. 줄/카드 근거를 개별 값의 근거로 소급하지 않는다.
CREATE TABLE value_evidence (
  id INTEGER PRIMARY KEY,
  item_id INTEGER REFERENCES resume_items(id) ON DELETE CASCADE,
  experience_id INTEGER REFERENCES experiences(id) ON DELETE CASCADE,
  field TEXT NOT NULL,
  value TEXT NOT NULL,
  source TEXT NOT NULL CHECK (source IN ('document', 'manual', 'answer', 'application')),
  source_ref TEXT NOT NULL DEFAULT '',
  text_hash TEXT NOT NULL DEFAULT '',
  start INTEGER NOT NULL DEFAULT -1,
  end INTEGER NOT NULL DEFAULT -1,
  status TEXT NOT NULL CHECK (status IN ('located', 'confirmed')),
  origin TEXT NOT NULL,
  created_at TEXT NOT NULL DEFAULT (datetime('now')),
  CHECK ((item_id IS NOT NULL) != (experience_id IS NOT NULL)),
  CHECK (source != 'document' OR (text_hash != '' AND start >= 0 AND end > start AND status = 'located'))
);
CREATE UNIQUE INDEX value_evidence_item ON value_evidence(item_id, field, value, source, source_ref, text_hash, start, end);
CREATE UNIQUE INDEX value_evidence_exp ON value_evidence(experience_id, field, value, source, source_ref, text_hash, start, end);
