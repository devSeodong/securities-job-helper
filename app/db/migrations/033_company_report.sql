-- 회사 「기업 분석」(증권사 리포트처럼 사업·실적·업계·딜·면접 질문). SWOT 글과 따로 두고, 앞 글은 company_swot_history 에 kind report·report-edit 로
ALTER TABLE company_swot ADD COLUMN report_md TEXT NOT NULL DEFAULT '';
ALTER TABLE company_swot ADD COLUMN report_json TEXT;
ALTER TABLE company_swot ADD COLUMN report_sources_json TEXT;
ALTER TABLE company_swot ADD COLUMN report_at TEXT;
ALTER TABLE company_swot ADD COLUMN report_edited_at TEXT;
