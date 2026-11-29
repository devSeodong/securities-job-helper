-- 경험 카드 분류(경력·인턴, 학교·학회 …). AI 가 한 번에 나누고, 동생이 바꿀 수 있다.
ALTER TABLE experiences ADD COLUMN category TEXT;
