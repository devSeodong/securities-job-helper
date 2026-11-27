# 증권사 취업 도우미

동생 한 명이 쓰는 로컬 Windows 앱. 실행 파일을 열면 127.0.0.1에 FastAPI 서버가 뜨고 기본 브라우저에 화면이 열린다.

## 설계 문서 (노션 「증권사 취업 도우미 · 프로젝트 본부」 하위)

요구사항 · MVP 범위, 화면 정의서 (v0.2), 데이터 모델 (SQLite), 시스템 구조 · 로컬 API · AI 파이프라인, 검증 계획 · 수용 기준.
화면은 피그마 「화면 v0.2 · 토스풍」 페이지(T-01~T-08)를 따른다. 기능 ID(F-xx)와 화면 ID(T-xx)를 커밋·PR 제목에 적는다.

## 구조

- `app/main.py` 앱 시작, 빈 포트, 브라우저 열기, 중복 실행 방지(`port.txt` + `/healthz`)
- `app/config.py` 데이터 폴더. 실행 파일과 분리. `SJH_DATA_DIR` 로 바꿀 수 있다
- `app/db/` SQLite(WAL). 스키마 변경은 `migrations/NNN_설명.sql` 새 파일로만. 기존 파일은 고치지 않는다
- `app/routes/` 화면별 라우트. 화면은 Jinja2 + htmx, 실시간 화면은 SSE
- `app/services/` 기능 로직 (ingest, refine, profile, cards, questions, postings, review, forms, browser, llm)
- `app/static/app.css` 토스풍 토큰. 피그마 변수 이름과 맞춘다

## 지켜야 할 규칙

- 원본 자료 파일은 읽기만 한다. 결과는 데이터 폴더 `outputs/` 에 쓴다.
- 연락처·주민번호·주소는 AI에 보내지 않는다. 가린 텍스트만 `chunks.text_clean` 에 둔다.
- AI 연결은 동생의 구독 계정 로그인이다(API 키 아님). 로그인 토큰은 keyring(Windows 자격 증명 관리자)에 둔다.
- 15인 심사는 설계상 GPT·Claude·Gemini × 5역할. 로그인된 모델만 앉고 빈 자리는 남은 모델이 나눈다 (`app/services/review/seats.py`).
- 같은 입력이면 AI를 다시 부르지 않는다(`llm_cache`). 문항 1회 검토 전송량 기본 4,000토큰 이하.
- 하지 않는 것: 캡차 우회, 동생 확인 없는 제출, 회원 전용 카페 자동 대량 수집.
- UI 문구는 한국어, 해요체, 첫 줄은 현재 상황을 말하는 문장.

## 명령

```bash
pip install -e ".[dev]"
python -m app.main        # 앱 실행
python -m pytest -q       # 테스트
```
