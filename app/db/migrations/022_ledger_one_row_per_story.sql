-- 중심 장부에서 경험 카드 하나는 줄 하나(이야기 줄)만 가진다. 예전 이력서 정리(대분류마다 AI)가 카드 하나를
-- 여러 묶음에 나눠 넣은 AI 줄(예: 프로젝트 카드마다 「프로그래밍 언어 · 자바」)이 남아 같은 값이 여러 번 보였다.
-- 카드마다 맨 처음 줄만 남기고 나머지 AI 줄을 지운다. 동생이 고친 줄·지운 줄은 그대로.
DELETE FROM resume_items
 WHERE source = 'ai' AND exp_id IS NOT NULL
   AND id NOT IN (SELECT MIN(id) FROM resume_items WHERE exp_id IS NOT NULL GROUP BY exp_id);
