-- 문항에서 꼭 보여 줘야 할 것: 키워드 2~3개 + 한 줄. 문항별 경험 나누기 AI 가 같이 적는다(따로 부르지 않음)
ALTER TABLE essay_questions ADD COLUMN focus_json TEXT;
