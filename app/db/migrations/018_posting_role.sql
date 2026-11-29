-- 한 공고에 여러 직무(모집 부문)가 묶인 경우 동생이 지원할 직무 하나를 고른다. 초안·검토는 그 직무 요건으로.
ALTER TABLE postings ADD COLUMN role TEXT;
