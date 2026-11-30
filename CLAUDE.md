# 커리어원장

(예전 이름: 증권사 취업 도우미. 데이터 폴더 `SecuritiesJobHelper`·레포 이름은 그대로 둔다)

동생 한 명이 쓰는 로컬 Windows 앱. 실행 파일을 열면 127.0.0.1에 FastAPI 서버가 뜨고 기본 브라우저에 화면이 열린다.

## 이 앱을 만드는 이유 (모든 작업의 기준)

1. 경험을 보기 좋게 정리해서 한눈에 볼 수 있게 한다
2. 누락되는 경험이 없게 한다
3. 필요한 경험은 채우게 한다
4. 그래서 편하게 취업 준비를 할 수 있게 한다

화면·기능을 만들 때 이 중 무엇을 돕는지 먼저 따진다. AI 결과는 글을 늘어놓지 말고 키워드·분류로 요약해 보여 주고, 자세한 건 눌러서 상세로 간다.

## 설계 문서 (노션 「증권사 취업 도우미 · 프로젝트 본부」 하위)

요구사항 · MVP 범위, 화면 정의서 (v0.2), 데이터 모델 (SQLite), 시스템 구조 · 로컬 API · AI 파이프라인, 검증 계획 · 수용 기준.
화면은 피그마 「화면 v0.2 · 토스풍」 페이지(T-01~T-08)를 따른다. 기능 ID(F-xx)와 화면 ID(T-xx)를 커밋·PR 제목에 적는다.

## 구조

- `app/main.py` 앱 시작, 빈 포트, 브라우저 열기, 중복 실행 방지(`port.txt` + `/healthz`)
- `app/config.py` 데이터 폴더. 실행 파일과 분리. `SJH_DATA_DIR` 로 바꿀 수 있다
- `app/db/` SQLite(WAL). 스키마 변경은 `migrations/NNN_설명.sql` 새 파일로만. 기존 파일은 고치지 않는다
- `app/routes/` 화면별 라우트. 화면은 Jinja2 + htmx, 실시간 화면은 SSE
- 자료 읽기(`app/services/ingest/extract.py`): 형식별로 읽은 뒤 원본 XML 의 모든 글과 대조해 빠진 글을 덧붙인다(`fill_missing`). HWP·HWPX 는 syhwp 로 한 번 더 읽어 합친다. kordoc 은 앱에 넣지 않고 테스트의 기준 판독기로만 쓴다
- 답변할 질문(`app/services/questions/`, T-04): 경험 카드 빈 칸(missing_json)마다 질문 하나, AI 호출 없음. 답은 가려서 그 칸에 넣고(차 있으면 덧붙임), 어느 칸에도 안 맞으면 `experiences.extra`. 「잘 모르겠어요」는 다시 묻지 않는다. 화면은 경험 카드별로 묶은 표(분류 순, 채울 칸 이름·칸 수)에서 카드를 눌러 그 카드의 빈 칸을 한 화면에서 아는 것만 채운다(`board`·`card_form`·`answer_card`, 「몰라요」·「이 경험은 묻지 않기」). 자소서 빈 자리는 위에 따로, 하나씩(`/questions?q=`). 확인된 정보로 답이 되는 어학 성적·자격증 날짜는 묻지 않고 채운다(`credentials.known_answer`)
- 공고(`app/services/postings/`, F-07·F-09, T-02·T-03): 주소로 읽거나(헤더·meta·CP949 순서로 디코딩, 글이 거의 없으면 화면 없는 크롬으로 그려 다시 읽고(`fetch.render_html`), 글이 3,000자 안 되고 본문 이미지가 있으면 이미지도 OCR, 옆 메뉴 글만 있고 본문이 이미지인 채용 페이지 때문) 본문을 붙여 넣는다. 같은 주소·같은 본문은 하나로 묶는다. 요건 카드는 본문 해시나 `card.VERSION`(카드 안 `_v`)이 바뀔 때만 AI 를 부른다. 한 공고에 직무가 여럿이면 카드 `roles` 에 나눠 받고 동생이 공고 화면에서 하나를 고른다(`postings.role`, `/postings/{id}/role`). 초안·검토·경험 추천은 `card.load` 로 공통 요건 + 고른 직무 요건을 쓴다. 답을 쓰기 시작한 자소서 문항은 공고가 바뀌어도 지우지 않는다. 로그인 필요한 페이지는 붙여 넣기로 안내한다. 자소서 문항은 대개 지원 사이트 로그인 뒤에 있어서 동생이 문항을 붙여 넣는다(`parse_essays`, `source=paste` 는 카드를 다시 만들어도 남는다). 로그인 뒤 지원서 화면의 문항은 크롬 확장이 그 화면을 읽을 때 저절로 가져온다. 공고 모음 사이트(링커리어 등)는 약관이 프로그램 수집을 막아서 앱이 돌아다니며 모으지 않는다. 동생이 평소 크롬에서 연 공고 한 건을 크롬 확장 패널의 「이 화면을 공고로 저장」으로만 넣는다(`/ext/posting`, 패널에 인기 공고 사이트 12곳 바로 가기 `SITES`(새 탭으로 열기만), iframe 글도 모음, 화면의 큰 이미지 주소도 보내 앱이 OCR 해서 붙임. 이미 넣은 공고는 이미지 글자가 생기거나 글이 늘었을 때만 본문을 바꾼다)
- 공고 자동 모으기(`app/services/postings/collect.py`, F-05·F-06, `/postings/found`): 공식 채용 API(사람인 오픈 API, 동생이 받은 access-key `collect.saramin_key`, 검색 낱말 `collect.keywords`, 하루 500번·되팔기 금지·출처 「사람인」 표시. 고용24 Open API 는 기업회원 전용이라 안 씀)와 동생이 넣은 증권사 채용 「목록」 페이지(`collect.pages`)만 읽는다. 페이지는 robots.txt 가 막으면 안 읽고, 링크 중 채용·모집·인턴 같은 낱말이 있는 것만 후보(메뉴 이름은 뺌), 링크가 없으면 화면 없는 크롬으로 한 번 그려 본다. 찾은 건 `found_postings` 에만 쌓고 동생이 「공고로 저장」을 눌러야 공고가 된다(주소로 읽기, 스크립트 화면은 그려서). 같은 주소는 한 번만, 「안 볼래요」는 다시 안 띄움, 마감 지난 건 안 띄움. 앱이 켜져 있으면 `collect.Scheduler` 가 30분마다 보고 마지막으로 돈 지 20시간 지났으면 뒤에서 한 번(`jobs` key `collect`, 설정 `collect.auto`). AI 호출 없음
- 자소서 편집기(`app/services/postings/essays.py`, F-10): 저장할 때마다 `essay_answers` 새 버전(같은 내용이면 안 늘림), 되돌리기도 새 버전으로 쌓는다. 글자 수는 공백 포함·공백 제외·바이트를 다 보여 준다. 경험 추천은 문항·공고 핵심 낱말과 경험 카드의 한글 두 글자 조각 겹침(AI 호출 없음)
- AI 초안(`app/services/postings/draft.py`, F-10): 공고당 AI 1번으로 문항별 경험을 겹치지 않게 나누고(`essay_plans`), 문항당 AI 1번으로 초안. 편집기 「쓸 경험」에서 체크한 경험이 있으면 나눈 경험 대신 그걸로 쓴다(`write_draft(exp_ids=)`). 문장마다 근거(E번호.칸, A번호 동생 답, P 공고)를 받고, 자료에 없는 사실은 「［빈 자리 N］」 + 질문(`essay_gaps` → `questions.origin='essay'`, T-04에 마감 순으로 먼저). 경험과 이어진 답은 그 경험 카드 칸에도 넣는다. 근거 없음·꾸밈말 문장은 앱이 따로 표시. 프롬프트를 바꾸면 `PLAN_VERSION`·`DRAFT_VERSION` 을 올린다
- 빠른 검토(`app/services/review/quick.py`, F-11): 최신 버전 하나를 AI 1번으로. 전송 6,000자(약 4,000토큰) 이하로 카드를 자른다. 점수 5가지·문장 단위 지적·꼬리 질문. 고친 문장은 카드 사실로만, 사실이 더 필요하면 질문(초안 빈 자리와 같은 `essay_gaps`). 같은 입력이면 지난 검토를 다시 보여 준다
- 15인 심사(`app/services/review/panel.py`, F-12·F-13, T-05a·T-05b): 혼자 읽기(15석, 같은 앞부분 + 역할 지시는 맨 뒤) → 같은 구절끼리 묶기(AI 없음) → 다른 모델 2명이 반박(한 사람에게 맡은 지적을 한 번에, 많아야 15번) → 판정(근거 구절 단 반박이면 풀림, AI 없음) → 남은 지적만 AI 1번으로 고친 문장. 모든 단계는 `review_events` 에 쌓고 실시간 화면은 SSE 로 다시 튼다. 따로 도는 스레드는 SQLite 연결을 따로 연다. 프롬프트의 지적 번호는 DB id 가 아니라 순번이라 다시 돌려도 캐시가 맞는다. 프롬프트를 바꾸면 `panel.VERSION` 을 올린다. 화면은 피그마 T-05a·T-05b 구성을 따르고, 실시간 글자는 CLI 스트리밍(`run_stream`, claude `stream-json`·gemini `stream-json`)을 `panel.LIVE` 에 두고 SSE `stream` 이벤트로 보낸다(글자 조각은 DB 에 안 남김)
- 자소서 규칙(`app/services/postings/rules.py`): 동생이 설정(모든 자소서)과 공고 화면(이 공고만)에 적는다. 초안·고친 문장 프롬프트는 지키게, 검토·심사 프롬프트는 어긴 곳을 짚게 넣는다. 앱이 규칙을 박아 두지 않는다. 편집기는 규칙에 괄호로 적힌 기호가 글에 있으면 알려만 준다
- AI 설명 글(총평·이유·반박)은 `|md` 필터로 가벼운 마크다운을 그린다. 자소서 본문·고친 문장은 마크다운 금지(`essays.plain` 으로 기호를 뺀다)
- 양식 채우기(`app/services/forms/`, F-14, T-06): DOCX·HWPX 를 zip 안 XML 그대로 다룬다(표 칸 찾기: 이름표→빈 칸, 머리글 줄+빈 줄, 질문 칸+다음 줄 빈 칸). 칸 짝 맞추기는 규칙 → 자소서 문항 글자 조각 겹침 → 남은 칸 이름표만 AI 1번(값은 안 보냄). 올린 양식은 데이터 폴더 `forms/` 사본, 작성본은 `outputs/지원서/` 새 파일. 없는 칸은 비워 두고 동생이 직접 입력. 검사: 글자 수·필수 칸·다시 읽어 잘림. HWP 양식(F-15)은 올릴 때 kordoc `to-hwpx`(`--engine auto`: 한/글 있으면 한/글로)로 HWPX 로 바꿔 같은 방식으로 채운다(`forms/hwp.py`, 작성본은 HWPX). kordoc 이 없는 PC 에선 HWPX 로 저장해 올리게 안내. 여기서는 kordoc 을 앱 밖 도구로 쓴다(PC 에 깔린 `kordoc` 또는 `SJH_KORDOC`)
- 웹 지원서(`app/services/apply/`, F-16·F-23, `/postings/{id}/apply`): 동생의 평소 크롬에 까는 확장(`app/extension/`, MV3 옆 패널, 「압축해제된 확장 프로그램 로드」로 한 번, 설정 「크롬 확장」에 순서·폴더 열기). 앱 전용 창(Playwright)은 없앴다. 패널은 지금 보는 탭 하나만 다루고 맨 위에 그 탭 제목을 보여 준다(탭을 바꾸면 따라감, 화면이 바뀌면 다시 읽음). 확장은 이 PC 의 앱 `127.0.0.1:47615` 의 `/ext/…`(`routes/ext.py`)에만 말한다: `X-SJH: 1` 머리글 + 고정 확장 ID(manifest `key` → `ext.EXT_ID`) 출처만 받는다(`ext.guard`). 「이 화면 읽기」는 모든 프레임에 `content.js` 를 붙여 칸을 화면 구조로 읽고(`__sjh.scan`, `data-sjh`), 앱이 `web.fields_from` → `web.plan`(양식 채우기 `forms.mapping`: 규칙 → 자소서 글자 조각 → 남은 이름표만 AI 1번, 값은 안 보냄, 자격·어학은 `credentials` 먼저)으로 칸마다 값과 앱/직접을 돌려준다. 「차례대로 하기」는 앱 칸은 커서를 옮기며 넣고(`fillSteps`). 칸 묶음은 큰 제목까지 이어 붙이고(「고등학교 > 재학기간」, 고등학교·대학원 칸을 대학교 값과 가름), 칸 name(`highschool.entranceDate`·`college[0].score` 같은 채용 솔루션 이름)은 `web.NAME_HINTS` 로 먼저 맞추며, 달력 칸은 `data-*` 의 YM·YMD 모양(2019.03)으로 넣는다, 직접 할 칸(동의 체크·비밀번호·인증·파일·내 자료에 없는 칸)은 주황 테두리·말풍선으로 짚고 동생이 채우면 다음으로(`point` → `sjh-done`). 비밀번호 칸은 자리만 세고 값은 읽지도 보내지도 않으며, `fill` 은 비밀번호·체크·파일을 막는다. 이미 적힌 칸은 건드리지 않는다. 지원 시작 화면이면 `web.entry_steps`. 동생이 직접 적은 값은 이름표 기준으로 `apply.answers` 에 기억(`/ext/typed`, 비밀번호·주민·계좌 같은 이름표와 자소서는 안 남김). 사이트 호스트 → 공고는 `apply.hosts`. 제출·다음·임시 저장은 누르지 않는다. 자소서 문항은 따로 누르지 않는다: 「이 화면 읽기」(`/ext/plan`)가 긴 글 칸을 찾으면 그 이름표를 문항으로 바로 넣는다(`web.import_essays`, `source=paste`, 같은 문항은 한 번만). 패널은 한 번 읽은 탭이 다음 화면으로 넘어가면(주소가 같아도) 다 뜬 뒤 저절로 다시 읽는다(`st.watch`). 「졸업 구분」을 골라야 학교 칸이 켜지는 화면(recruiter.co.kr)처럼 꺼진 칸(disabled)도 읽어 두고(`off`), 「차례대로 하기」는 앞 칸(라디오·목록)을 넣은 뒤 켜질 때까지 잠깐 기다려 이어 채운다. 칸이 켜지거나 새로 생기면(「추가」 버튼) content.js 가 `sjh-dom` 을 보내 패널이 다시 읽는다(앱이 채우는 중·길잡이 중엔 안 읽음)
- `app/services/` 기능 로직 (ingest, refine, profile, ledger, questions, postings, review, forms, browser, llm)
- 중심 장부(`app/services/ledger/`, v3): 이 사람의 이력·경험 전부를 담는 단 하나의 장부. 메뉴(내 경험·이력서 항목·질문·지원서·양식·자소서·노션)는 장부의 보기·편집 화면이고, 자기만의 저장소나 따로 정리하는 AI 를 두지 않는다. 장부 AI(`prompt.py`, `update._run_batch`)가 문단을 읽고 이력서 표준표(`resume_catalog`) 줄(`resume_items`)을 바로 쓴다: 경험인 줄은 이야기(`experiences`, 상황·역할·한 일·결과·숫자)를 `exp_id` 로 잇고, 학력·자격·어학·병역 같은 줄은 칸만(`ledger/items.py`). 모든 문단을 「줄 N의 근거」(`para_verdicts.experience_id`·`item_id`, `item_sources`)나 「이력 아님(이유)」로 판정(문단 내용 해시 기준). 답에서 빠진 문단은 다시 보내고, 경험 카드는 지우지 않는다. 묶음을 못 받은 경험 카드는 「추가 경험」 줄로(`place_orphans`, 누락 0). 경험 하나가 여러 묶음에 들어가면(해커톤 + 수상, 인턴 + 핵심성과, 교육 수료) 이야기는 대표 줄 하나, 나머지는 답의 `rows` 로 칸 줄만. 문단을 다 읽으면 장부 점검(`ledger/audit.py` `finish`, 「장부 새로 정리」·폴더 감시 뒤): 「이력 아님」 문단을 앞부분만 큰 묶음으로 두 번째로 보고(`recheck`, 고른 문단은 판정을 지워 다시 읽음, 한 번 본 문단은 `ledger.rechecked`) → 경험 카드·칸 줄 목록만 보고 모든 대분류 기준으로 빠진 줄을 더하고 같은 경험 카드를 합친다(`run`·`merge`, 제목 조각이 안 겹치면 안 합침, 입력 해시 `ledger.audit`). 프롬프트를 바꾸면 `audit.VERSION`·`RECHECK_VERSION` 을 올린다. 경험 분류(`experiences.category`)는 줄의 묶음에서(`items.category_of`, AI 없음, 동생이 고른 분류는 그대로). 앱이 옮긴 줄(auto)은 고치지 않고 같은 「…명」 AI 줄을 두어 화면에서 합친다. 동생이 고친 줄(user)은 빈 칸만 채우고, 지운 줄(hidden)은 건드리지 않는다. 새 방식으로 처음 정리하거나 「처음부터 다시 읽기」는 판정·AI 칸 줄을 지우고 다시 읽는다(`resume.build`·`rebuild`, 설정 `ledger.version` = `prompt.STRUCTURE`). 같은 묶음·같은 「…명」 칸 줄은 하나로 합친다(`items.dedupe`), 경험 카드 하나엔 줄 하나. 프롬프트 문구를 바꾸면 `prompt.VERSION` 을, 장부 구조가 바뀌어 다시 읽어야 할 때만 `prompt.STRUCTURE` 를 올린다
- 내 경험(`/experiences`, T-01 에서 분리): 경험 카드 목록·자료마다 다른 값·관심 직무별 더 필요한 경험(`app/services/ledger/gaps.py`, `job_gaps`). 직무(설정 `collect.jobs`)당 AI 1번, 경험 카드(가린 글)만 보낸다. 경험 카드가 바뀌면 「다시 살펴보기」만 띄우고 저절로 부르지 않는다. 프롬프트를 바꾸면 `gaps.VERSION` 을 올린다. 화면은 위에 요약 숫자·분류 필터(전체·분류별·채울 칸 있음, JS 로 거름), 그 아래 경험 장부 표(기간·경험+한 줄 요약·분류·성과 조각 두 개(숫자만 굵게, `numbold`)·키워드 3개·채울 칸, 줄을 누르면 상세)로. 표 한 줄엔 긴 글을 넣지 않는다: 요약은 「한눈에」 `one_line` 이 있으면 그것, 없으면 역할 첫 줄을 40자로, 성과는 `numbers` 가 있으면 그것, 없으면 숫자 칸을 ; · 로 나눈 숫자 조각(`routes/experiences.metric_bits`) 두 개 + 「외 N개」, 직무별 빈 곳은 맨 아래 칸들로. 카드에 긴 글을 넣지 않는다. 직무 목록은 키워드 칩(`key`)만, 이유·방법은 `/experiences/gaps/{직무}` 상세에. 경험 카드 분류(`app/services/ledger/category.py`, `experiences.category`): 장부 줄의 묶음에서 정한다(AI 없음, 예전 카드는 「장부 묶음대로 나누기」). 동생이 상세 화면에서 바꿀 수 있다 경험 상세(`/experiences/{id}`): 요약 숫자 → 상황·역할·한 일·결과 4칸(항목) → 숫자 전후 막대 → 기술·채울 칸 → 자료별 문단 막대(눌러 펼침) → 원문 카드는 접어 둠. 「한눈에」 요약(`app/services/ledger/digest.py`, `experience_digests`)은 카드 8개씩 AI 1번, 카드 글만 보내고 카드가 바뀌면 「다시 정리」만 띄운다. 요약이 없으면 칸을 줄로 나눠 겹친 줄을 뺀다. 프롬프트를 바꾸면 `digest.VERSION` 을 올린다. 경험 장부는 상황·역할·한 일·결과·숫자 칸은 덧붙이고(같은 내용을 다르게 쓴 건 무시), 이름·기간만 「자료마다 달라요」로 묻는다
- 이력서 항목(`app/services/profile/resume.py`, `/resume`, `resume_items`) = 중심 장부의 줄을 보고 고치는 화면. 표준표 `resume_catalog.CATALOG_TEXT`(대분류 19개 + 추가 경험, 묶음 약 290개, 필수 아닌 칸까지. 사람인·잡코리아·삼성·현대차·NCS 등 공개 양식을 합친 것). 이력서만의 AI 는 없다: 「장부 새로 정리」(`/resume/build`)는 장부 AI 로 안 읽은 문단을 읽고, 「처음부터 다시 읽기」(`/resume/rebuild`)는 다시 읽는다. 이름·학교·자격·어학·병역·관심 직무는 앱이 옮기고(`refresh_auto`, source `auto`, 자격·어학 규칙 값은 장부 줄이 없을 때만). 화면에 「문단이 간 곳: 경험 · 이력서 정보 · 그 밖」(`paragraphs`). 확장이 지원서에서 동생이 손으로 적은 칸(isTrusted change, 비밀번호·파일·체크·자소서 빼고)은 `/ext/typed` → `resume.learn` 으로 그 칸(`r_key`: phone·cert.1.date 같은 기본 키도)에 source `user` 로 넣고, 맞는 칸이 없으면 이름표로만(`apply.answers`, 화면 「칸을 못 찾은 값」, `adopt_answers` 가 예전 값을 옮김). 경험 카드에서 온 줄을 고치면 그 카드 `extra`(보충)에도 넣는다(`_to_card`). 우대사항·희망 조건·추천인·증빙서류(how `user`)는 AI 에 안 보내고 직접 적는다. 동생이 고친 줄(`user`)·지운 줄(`hidden`)은 다시 정리해도 그대로. 지원서·양식 칸은 칸 name(`key_by_name`: `career[0].company` 같은 채용 솔루션 이름) → 양식 규칙 → 제목+이름표(`key_by_label`: 제목의 묶음 이름·`HEADINGS`, 칸 이름·`SYNONYMS`)로 `r.묶음.번호.칸` 에 맞춘다. 읽기 전용 칸 옆에 「학교검색·자격증검색」 버튼이 있으면 확장이 그 창을 열어 이름으로 검색하고 똑같은 결과가 하나일 때만 고른다(`__sjh.pick`, 같은 화면 안 창만). 여러 개·없음이면 직접 고르게 짚는다
- 자격증·어학(`app/services/profile/credentials.py`): 따로 AI 를 부르지 않는다. 중심 장부의 자격증·공인외국어시험 줄을 읽는다(`all_items`). 동생이 질문에 답한 어학 점수는 `profile.credentials_user` → 장부 auto 줄로. 경험 카드 빈 칸이 이미 아는 어학 성적을 물으면 묻지 않고 카드 보충에 채운다
- 노션 내보내기(`app/services/notion/`, F-28): 설정의 「노션으로 로그인」 버튼(공개 통합 OAuth, 리디렉션 `http://localhost:47615/settings/notion/callback`, 노션은 IP 주소를 받지 않음)이 기본이고, 내부 통합 시크릿 직접 넣기는 예비. 노션 토큰은 keyring(Windows 자격 증명 관리자)에만 둔다. 공개 통합 client_id/secret 은 `notion_oauth.json`(깃 제외)이나 환경 변수로 넣는다. 「경험 장부」 페이지 = 요약 3줄 + 인라인 표 「경험 카드」(분류 select·기간·역할·키워드·채울 칸, 카드마다 한 줄 페이지). 다시 내보내면 바뀐 카드만 고친다(`notion.rows` 해시). 보드 보기는 API 로 못 만들어 동생이 표에서 한 번 고른다. 경험 카드만 올리고 프로필 정보는 올리지 않는다. 같은 내용을 `outputs/경험장부.md` 로도 분류별로 남긴다
- 지원 현황(`app/services/applications.py`, F-17, T-07): 단계는 `postings.status`. 답 저장 → 쓰는 중, 빠른 검토·15인 심사 → 검토 중으로 앱이 올리고, 제출은 동생이 「제출했어요」를 눌러야만 바뀐다. 그때 자소서 최신 답과 양식 작성본을 `outputs/제출본/` 에 사본으로 남긴다. 카드의 다음 할 일 한 줄은 AI 호출 없음
- AI 사용량(`app/services/llm/usage.py`, F-19, T-08): 구독이라 원 대신 이번 달 호출 수로 한도. 캐시로 다시 쓴 답은 안 셈. `complete_json` 과 15인 심사 시작 전에 `usage.check`. 80% 넘으면 15인 심사는 막음(설정). 15인 심사는 보내기 전 미리 보기(설정)
- 설정·백업(F-21, T-08): 백업은 데이터 폴더의 DB(SQLite backup API)·outputs·forms·profile 을 `backups/백업_*.zip` 으로, 최근 10개. 폴더 고르기는 그 PC 의 기본 창(`app/services/pick.py`: 윈도우 PowerShell, 맥 osascript)
- `app/static/app.css` 토큰(이름은 피그마 변수와 맞춤). v4 「장부」 구성: 왼쪽 메뉴(`base.html` `.side`, 묶음 「장부」, 메뉴 옆 숫자 `nav_counts`, 아래 AI 사용량·마지막 정리·밝기 버튼), 상자 없는 큰 숫자(`.xstat`, 위 잉크 선), 밑줄 탭(`.xfilter`·`.segtabs`), 목록은 장부 표(`.ltable`), 포인트는 파랑(성과)·주황(채울 칸) 두 색. 색 띠·알약 칩·그림자는 쓰지 않는다. 템플릿 전역 변수와 겹치지 않게 base 의 변수는 `side_` 로 시작한다. 이전 구성은 `backup/design-v3` 브랜치. 밝기는 앱 설정 `ui.theme`(밝게·어둡게, 위 메뉴 버튼·설정 「화면」)만 따르고 브라우저·컴퓨터 설정은 따르지 않는다. 크롬 확장 패널도 `/ext/hello` 의 `theme` 으로 같은 밝기를 쓴다
- 진행 표시(`app/static/app.js`, 모든 화면): 오른쪽 아래 작은 칩(누르면 자세히 펼침)이 `/progress`(폴더 읽기 `pipeline.PROGRESS`·경험 장부 `ledger.update.PROGRESS`, 몇 번째/전체·남은 시간 어림)를 2초마다 묻는다. 되돌릴 수 없는 버튼은 form `data-confirm`(버튼 이름 `data-confirm-ok`)으로 앱 안 모달(`sjhConfirm`)이 묻는다. 브라우저 기본 alert·confirm·prompt 는 쓰지 않는다. POST 버튼은 누르면 막히고, 주소 모양(`HINTS`)으로 「AI가 … 하고 있어요 · n초 지났어요 · 보통 걸리는 시간」을 띄운다. 새 오래 걸리는 버튼을 만들면 `HINTS` 에 한 줄 더한다. 경험 장부는 AI 를 부른 갱신마다 설정 `ledger.last_run`(시각·새 경험·보강·파일)에 남겨 「마지막 갱신 오늘 오후 7:12」와 카드의 「최근 갱신」으로 보여 준다. 화면을 떠나도 계속 돌아야 하는 AI 작업은 `app/services/jobs.py` `start(key, …)`로 뒤에서 돌리고(같은 key 는 한 번만, SQLite 연결 따로), `/progress` 가 도는 일과 끝난 알림을 준다. `jobs.start_for` 를 쓰는 버튼: AI 초안(`draft:공고:문항`)·문항별 경험 나누기(`plan:`)·빠른 검토(`review:`)·공고 다시 확인(`posting:`)·직무별 빈 곳(`gaps:`)·노션 내보내기(`notion`). 화면은 `busy(key)` 로 버튼 대신 「하는 중」(`data-job`)을 띄우고, 끝나면 그 화면을 새로 고쳐 알림을 보여 준다. 테스트는 `jobs.SYNC=True`(conftest)로 그 자리에서 끝낸다

## 지켜야 할 규칙

- 원본 자료 파일은 읽기만 한다. 결과는 데이터 폴더 `outputs/` 에 쓴다.
- 연락처·주민번호·주소는 AI에 보내지 않는다. 가린 텍스트만 `chunks.text_clean` 에 둔다.
- AI 연결은 동생의 구독 계정이다(API 키 아님). 동생 PC의 공식 CLI(Claude Code `claude -p`, Gemini CLI `gemini`)를 앱이 불러 쓰고, 로그인은 동생이 CLI로 직접 한다. 앱은 로그인 정보·토큰을 받거나 보관하지 않는다(Claude 약관). CLI는 빈 임시 폴더에서 도구 없이 실행한다 (`app/services/llm/`).
- 15인 심사는 설계상 GPT·Claude·Gemini × 5역할. 로그인된 모델만 앉고 빈 자리는 남은 모델이 나눈다 (`app/services/review/seats.py`).
- 같은 입력이면 AI를 다시 부르지 않는다(`llm_cache`). 문항 1회 검토 전송량 기본 4,000토큰 이하.
- 하지 않는 것: 캡차 우회, 동생 확인 없는 제출, 회원 전용 카페 자동 대량 수집.
- UI 문구는 한국어, 해요체, 첫 줄은 현재 상황을 말하는 문장.

## 실행 파일

- `packaging/sjh.spec`(PyInstaller): 윈도우에서 `pyinstaller packaging/sjh.spec` → `dist/커리어원장/커리어원장.exe`. 아이콘은 `packaging/icon.ico`(맥 `icon.icns`, 원본 `icon.png`), 브라우저 탭은 `static/favicon.png`. templates·static·migrations·extension·`notion_oauth.json`(있으면)을 묶는다

## 명령

```bash
pip install -e ".[dev]"
python -m app.main        # 앱 실행
python -m pytest -q       # 테스트 (kordoc 이 있으면 읽기 누락 비교도 돈다: npm i -g kordoc)
```
