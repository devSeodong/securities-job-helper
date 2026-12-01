-- 초안 빈 자리 질문에 답하거나 「몰라요」 한 때의 자소서 버전. 그 뒤로 버전이 바뀌면 「초안에 필요한 답」 목록에서 접는다
ALTER TABLE essay_gaps ADD COLUMN done_version INTEGER;
