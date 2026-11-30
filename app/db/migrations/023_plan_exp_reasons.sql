-- 문항별 경험 나누기: 경험마다 고른 까닭 한 줄({"3": "상담 ERP 전 주기 경력"}). 쓸 경험 목록에 그 경험 밑에 보여 준다.
ALTER TABLE essay_plans ADD COLUMN exp_reasons_json TEXT;
