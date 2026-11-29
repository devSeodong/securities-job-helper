-- 007: F-10 AI 초안. 공고 단위로 문항별 경험을 나누고, 근거 있는 문장만으로 초안을 쓴다.
-- 근거가 없는 자리는 빈 자리로 두고 동생에게 묻는다(essay_gaps → questions origin='essay').

CREATE TABLE essay_plans (
  essay_question_id INTEGER PRIMARY KEY REFERENCES essay_questions(id) ON DELETE CASCADE,
  experience_ids_json TEXT NOT NULL DEFAULT '[]',
  reason TEXT,
  created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

-- 초안을 쓰다 모자란 사실. 경험과 이어지면 답을 그 경험 카드 칸에 넣는다(다음 공고에서도 다시 안 물음).
CREATE TABLE essay_gaps (
  id INTEGER PRIMARY KEY,
  essay_question_id INTEGER NOT NULL REFERENCES essay_questions(id) ON DELETE CASCADE,
  experience_id INTEGER REFERENCES experiences(id) ON DELETE SET NULL,
  field TEXT,            -- period·situation·role·action·result·metrics·extra, 경험이 없으면 note
  ask TEXT NOT NULL,
  why TEXT,
  answer TEXT,
  status TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open','answered','unknown')),
  created_at TEXT NOT NULL DEFAULT (datetime('now')),
  UNIQUE (essay_question_id, ask)
);

ALTER TABLE essay_answers ADD COLUMN source TEXT NOT NULL DEFAULT 'user';   -- 'user' | 'ai'
ALTER TABLE essay_answers ADD COLUMN notes_json TEXT;                       -- AI 초안의 문장별 근거·표시
