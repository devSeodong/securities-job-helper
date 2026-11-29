-- 009: F-12·F-13 15인 모의 심사. 이벤트마다 몇 번 자리인지, 반박의 입장(동의·반박·일부)을 남긴다.
ALTER TABLE review_events ADD COLUMN seat INTEGER;
ALTER TABLE review_events ADD COLUMN stance TEXT;     -- agree·rebut·partly (kind = rebut·counter 일 때)
ALTER TABLE review_issues ADD COLUMN quote TEXT;      -- 지적한 답의 구절(답에 그대로 있는 것만)
ALTER TABLE review_issues ADD COLUMN need_info TEXT;  -- 고치려면 동생에게 물어야 할 것
ALTER TABLE review_issues ADD COLUMN no INTEGER;        -- 15인 심사의 쟁점 번호(1부터)
ALTER TABLE review_issues ADD COLUMN dismissed INTEGER NOT NULL DEFAULT 0;   -- 동생이 「넘어가기」
