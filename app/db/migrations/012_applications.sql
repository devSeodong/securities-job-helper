-- F-17 지원 현황: 제출 기록·제출본 보관·결과
ALTER TABLE postings ADD COLUMN submitted_at TEXT;      -- 동생이 「제출했어요」를 누른 때
ALTER TABLE postings ADD COLUMN submitted_dir TEXT;     -- outputs/제출본/… (그때의 자소서·작성본 사본)
ALTER TABLE postings ADD COLUMN announce_at TEXT;       -- 발표일(동생이 적음)
ALTER TABLE postings ADD COLUMN result TEXT;            -- pass·fail·wait·other
ALTER TABLE postings ADD COLUMN result_note TEXT;
