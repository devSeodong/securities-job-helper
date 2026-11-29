-- 005: T-04 보충 질문. 경험 카드의 빈 칸(missing)을 질문으로 만들고, 답을 카드에 채운다.
-- questions.field: 답을 넣을 경험 카드 칸 (period·situation·role·action·result·metrics, 못 정하면 extra)
-- questions.missing: 질문을 만든 빈 칸 문장 그대로. 같은 빈 칸으로 질문을 두 번 만들지 않는다.
ALTER TABLE questions ADD COLUMN field TEXT;
ALTER TABLE questions ADD COLUMN missing TEXT;
ALTER TABLE questions ADD COLUMN created_at TEXT;
CREATE UNIQUE INDEX idx_questions_missing ON questions(origin, origin_id, missing);

-- 어느 칸에도 딱 맞지 않는 보충 답(근거·이유 등)은 여기에 모은다. 카드 글에도 들어간다.
ALTER TABLE experiences ADD COLUMN extra TEXT;
