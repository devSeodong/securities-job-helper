-- 추출된 사실을 버리지 않고 경험과의 불확실한 연결만 따로 검토한다.
CREATE TABLE ledger_links (
  item_id INTEGER NOT NULL REFERENCES resume_items(id) ON DELETE CASCADE,
  experience_id INTEGER NOT NULL REFERENCES experiences(id) ON DELETE CASCADE,
  status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'accepted', 'rejected')),
  reason TEXT NOT NULL,
  updated_at TEXT NOT NULL DEFAULT (datetime('now')),
  PRIMARY KEY(item_id, experience_id)
);
