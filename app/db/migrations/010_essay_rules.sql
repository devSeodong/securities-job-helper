-- 010: 동생이 적는 자소서 규칙. 모든 자소서 공통은 settings 의 essay.rules, 공고별로 더할 규칙은 여기.
ALTER TABLE postings ADD COLUMN essay_rules TEXT;
