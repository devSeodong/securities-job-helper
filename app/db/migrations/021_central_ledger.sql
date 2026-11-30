-- 중심 장부(v3): 장부 AI 가 문단을 읽고 이력서 표준표 줄(resume_items)을 바로 만든다.
-- 경험인 줄은 이야기(experiences)를 exp_id 로 잇는다. 문단 판정은 경험 카드뿐 아니라 줄(item_id)도 가리킨다.
-- 판정을 지우고 다시 읽는 일은 AI 를 많이 부르므로 여기서 하지 않는다(화면의 「장부 다시 정리」).
ALTER TABLE para_verdicts ADD COLUMN item_id INTEGER;
CREATE INDEX idx_para_verdicts_item ON para_verdicts(item_id);
CREATE TABLE item_sources (
  item_id INTEGER NOT NULL,
  text_hash TEXT NOT NULL,
  PRIMARY KEY (item_id, text_hash)
);
CREATE INDEX resume_items_exp ON resume_items(exp_id);
