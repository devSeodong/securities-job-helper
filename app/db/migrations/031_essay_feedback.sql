-- 답에서 문장을 골라 단 피드백. 다음 AI 초안 다시 쓰기에 그 문장만 그 말대로 고친다
CREATE TABLE essay_feedback (
  id INTEGER PRIMARY KEY,
  essay_question_id INTEGER NOT NULL REFERENCES essay_questions(id) ON DELETE CASCADE,
  quote TEXT NOT NULL,
  note TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'used')),
  used_version INTEGER,
  created_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX essay_feedback_q ON essay_feedback(essay_question_id, status);
