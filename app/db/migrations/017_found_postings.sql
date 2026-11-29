-- F-05·F-06 공고 자동 모으기: 공식 채용 API(고용24)와 증권사 채용 페이지에서 찾은 공고 후보.
-- 동생이 「공고로 저장」을 눌러야 postings 에 들어간다. 「안 볼래요」는 다시 띄우지 않는다.
CREATE TABLE found_postings (
  id INTEGER PRIMARY KEY,
  source TEXT NOT NULL,              -- 'work24' 또는 'page'
  source_name TEXT NOT NULL,         -- 고용24 · 증권사 이름
  url TEXT NOT NULL UNIQUE,
  ext_id TEXT,                       -- 고용24 구인인증번호
  title TEXT NOT NULL,
  company TEXT NOT NULL DEFAULT '',
  deadline TEXT,
  meta TEXT NOT NULL DEFAULT '',     -- 지역·경력 같은 짧은 정보
  status TEXT NOT NULL DEFAULT 'new' CHECK (status IN ('new', 'saved', 'hidden')),
  posting_id INTEGER REFERENCES postings(id) ON DELETE SET NULL,
  found_at TEXT NOT NULL
);
CREATE INDEX found_postings_status ON found_postings(status, found_at);
