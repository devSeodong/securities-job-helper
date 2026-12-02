-- 회사 분석 「최근 30일 소식」: AI 가 웹에서 찾은 최근 기사·커뮤니티 반응(회사마다 하나, 다시 찾으면 덮음)
ALTER TABLE company_swot ADD COLUMN recent_json TEXT;
ALTER TABLE company_swot ADD COLUMN recent_at TEXT;
