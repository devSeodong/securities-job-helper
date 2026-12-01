-- 경험의 소속(그 일을 한 회사·발주처·기관·학교). 동생이 상세 화면에서 장부의 경력·학교 줄을 고르거나(org_item_id) 직접 적는다(org).
-- 비어 있으면 묶인 이력서 줄의 회사명·발주처·기관명 칸에서 앱이 찾아 보여 준다(items.org_of).
ALTER TABLE experiences ADD COLUMN org TEXT;
ALTER TABLE experiences ADD COLUMN org_item_id INTEGER;
