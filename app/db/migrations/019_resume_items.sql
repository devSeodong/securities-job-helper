-- 이력서 항목: 학력·경력·프로젝트·어학·자격·수상·교육 … 을 정해진 칸으로. 지원서·양식 채우기가 이 표만 본다.
-- source: auto(기본 정보·자격에서 앱이 옮김) · ai(경험 카드를 AI 로 나눔) · user(동생이 고치거나 더함) · hidden(동생이 지움)
CREATE TABLE resume_items (
  id INTEGER PRIMARY KEY,
  section TEXT NOT NULL,
  pos INTEGER NOT NULL DEFAULT 0,
  data_json TEXT NOT NULL DEFAULT '{}',
  source TEXT NOT NULL DEFAULT 'ai',
  exp_id INTEGER,
  updated_at TEXT DEFAULT (datetime('now'))
);
CREATE INDEX resume_items_section ON resume_items(section, pos);
