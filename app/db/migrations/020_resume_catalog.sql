-- 이력서 항목을 표준표(대분류 19개 + 추가 경험)로 바꾼다. 묶음·칸 이름이 바뀌어 예전 줄은 지우고 다시 정리한다.
DELETE FROM resume_items;
DELETE FROM settings WHERE key = 'resume.hash';
