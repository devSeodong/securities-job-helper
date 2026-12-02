-- 문항마다 회사 분석(SWOT) 참고 켜기·끄기. NULL 이면 문항 글로 정한다(지원 동기·포부·회사를 묻는 문항만 켬)
ALTER TABLE essay_questions ADD COLUMN use_swot INTEGER;
