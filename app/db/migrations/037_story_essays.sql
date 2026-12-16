-- 합격 수기를 자소서에 참고: 수기마다 AI 가 나눈 문항·구성(한 번만), 문항마다 참고 켜기·끄기(NULL 이면 앱이 정함)
ALTER TABLE success_stories ADD COLUMN parsed_json TEXT;
ALTER TABLE success_stories ADD COLUMN parsed_hash TEXT;
ALTER TABLE essay_questions ADD COLUMN use_stories INTEGER;
