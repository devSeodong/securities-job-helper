-- 「내 경험」 관심 직무별 더 필요한 경험. 직무마다 마지막 결과 하나.
CREATE TABLE job_gaps (
  job TEXT PRIMARY KEY,
  ledger_hash TEXT NOT NULL,
  result_json TEXT NOT NULL,
  provider TEXT,
  created_at TEXT NOT NULL DEFAULT (datetime('now'))
);
