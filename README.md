<div align="center">

<img src="docs/images/icon.png" width="120" alt="커리어원장 아이콘">

# 커리어원장

**증권사 취업 준비생을 위한 커리어 원장(元帳).**<br>
흩어진 취준 자료를 AI가 읽어, 내 이력과 경험을 빠짐없이 하나의 장부로.<br>
그 장부로 공고 분석 · 자소서 · 모의 심사 · 지원서 채우기까지, 내 PC 안에서.

![Windows](https://img.shields.io/badge/Windows-local%20app-0078D6?logo=windows&logoColor=white)
![Python](https://img.shields.io/badge/Python-3.11+-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-htmx-009688?logo=fastapi&logoColor=white)
![SQLite](https://img.shields.io/badge/SQLite-WAL-003B57?logo=sqlite&logoColor=white)
![AI](https://img.shields.io/badge/AI-Claude%20%C2%B7%20Gemini%20CLI-D97757)
![Chrome](https://img.shields.io/badge/Chrome-MV3%20extension-4285F4?logo=googlechrome&logoColor=white)

</div>

<br>

<p align="center">
  <img src="docs/images/experiences.png" width="900" alt="내 경험: 분류별 경험 카드 격자">
</p>

## 왜 만들었나

취업 준비 자료는 폴더 여기저기 흩어져 있어요. 예전 자소서, 이력서 PDF, 한글 파일, 활동 증명서, 메모 한 줄. 지원할 때마다 그걸 다시 뒤지고, 꼭 하나씩 빼먹어요.

**원장(元帳)** 은 증권사와 회계에서 모든 거래를 빠짐없이 모아 둔 기본 장부예요. 커리어원장은 내 이력과 경험을 그렇게 모아요. 그리고 네 가지만 지켜요.

> **① 한눈에** 경험을 보기 좋게 정리해요 &nbsp;·&nbsp; **② 누락 0** 빠지는 경험이 하나도 없게 &nbsp;·&nbsp; **③ 채우기** 필요한 경험은 질문으로 채우고 &nbsp;·&nbsp; **④ 편하게** 그래서 취업 준비가 편해지게

## 중심 장부

모든 것은 **장부 하나**에서 시작해요. 메뉴마다 따로 정리하는 AI는 없어요. 모든 화면이 이 장부를 보고 고쳐요.

```mermaid
flowchart LR
    F["📁 취준 폴더<br/>PDF · DOCX · HWP · XLSX<br/>PPTX · 이미지 · 메모"] --> R["문단으로 읽기<br/>원본 XML 대조로 빠진 글 채우기<br/>연락처·주민번호·주소 가리기"]
    R --> AI{{"장부 AI<br/>문단마다 판정"}}
    AI --> L[("중심 장부<br/>이력서 표준표 줄<br/>+ 경험 카드")]
    L --> CK{{"장부 점검<br/>빠진 줄 · 겹친 카드<br/>「이력 아님」 다시 보기"}}
    CK --> L
    L --> V1["내 경험"] & V2["이력서 항목"] & V3["답변할 질문"] & V4["자소서 · 검토"] & V5["양식 · 웹 지원서"] & V6["노션"]
```

- **이력서 표준표**: 사람인 · 잡코리아 · 대기업 · NCS 공개 양식을 합친 **대분류 19개, 묶음 약 290개**. 학력부터 수상, 교육, 보유 기술까지 모두 이 틀에 들어가요.
- **문단 단위 판정**: 모든 문단이 「어느 줄의 근거」이거나 「이력 아님(이유)」 중 하나로 판정돼요. 답에서 빠진 문단은 다시 보내요.
- **누락 0**: 한 경험이 여러 칸에 들어가면 칸마다 줄을 만들어요(해커톤 → 해커톤 + 수상). 어디에도 안 맞으면 「추가 경험」으로 넣어요. 다 읽은 뒤 한 번 더 점검해요.
- **내가 고친 건 그대로**: 직접 고친 줄과 지운 줄은 다시 정리해도 건드리지 않아요.

<table>
  <tr>
    <td width="50%"><img src="docs/images/resume.png" alt="이력서 항목"></td>
    <td width="50%"><img src="docs/images/detail.png" alt="경험 상세"></td>
  </tr>
  <tr>
    <td align="center"><b>이력서 항목</b> · 표준표 대분류별로 채운 장부</td>
    <td align="center"><b>경험 상세</b> · 상황 · 역할 · 한 일 · 결과 · 숫자</td>
  </tr>
</table>

## 무엇을 하나

| | 기능 | 하는 일 |
| :-: | --- | --- |
| 📥 | **자료 읽기** | 폴더를 지켜보다 파일이 생기거나 바뀌면 다시 읽어요. HWP는 판독기 두 개로 읽고, 이미지는 OCR 해요. |
| 🗂️ | **내 경험** | 경험 카드를 분류별 격자로 보여 줘요. 관심 직무에 더 필요한 경험도 짚어 줘요. |
| ❓ | **답변할 질문** | 카드의 빈 칸마다 질문 하나. 아는 것만 답하면 그 칸에 들어가요. AI를 부르지 않아요. |
| 📰 | **공고** | 주소 · 붙여 넣기 · 크롬 확장으로 넣으면 요건 카드로 요약해요. 사람인 오픈 API로 새 공고도 찾아요. |
| ✍️ | **자소서** | 문항마다 경험을 겹치지 않게 나눠 초안을 써요. 문장마다 근거를 달고, 모르는 사실은 지어내지 않고 물어요. |
| 🧑‍⚖️ | **15인 모의 심사** | 여러 모델이 역할을 나눠 읽고, 서로 반박하고, 남은 지적만 고쳐요. 실시간으로 흘러나와요. |
| 📄 | **양식 채우기** | 회사 DOCX · HWPX(HWP는 변환) 지원서 양식의 표 칸을 찾아 장부 값으로 채워요. |
| 🧩 | **웹 지원서** | 크롬 옆 패널이 지원서 칸을 읽고 하나씩 채워요. 동의 · 비밀번호 · 인증 · 제출은 직접 하도록 짚어만 줘요. |
| 📊 | **그 밖** | 지원 현황, AI 사용량 한도, 노션 내보내기, 백업. |

<p align="center">
  <img src="docs/images/questions.png" width="800" alt="답변할 질문">
</p>

## 내 자료는 내 PC에만

- 🔒 **로컬 실행**: 서버는 `127.0.0.1` 에만 떠요. 자료와 장부는 모두 내 PC의 데이터 폴더에 있어요.
- 🙈 **가린 글만 AI로**: 연락처 · 주민번호 · 주소는 보내기 전에 가려요.
- 🔑 **내 구독, 공식 CLI**: AI는 내가 로그인한 [Claude Code](https://docs.claude.com/en/docs/claude-code) · [Gemini CLI](https://github.com/google-gemini/gemini-cli) 를 불러 써요. 앱은 로그인 정보나 토큰을 받지도 보관하지도 않아요.
- ♻️ **같은 입력이면 다시 안 불러요**: 응답 캐시와 월간 호출 한도가 있어요.
- ✋ **대신 누르지 않아요**: 원본 파일은 읽기만 해요. 비밀번호 칸은 읽지도 채우지도 않아요. 동의 · 제출 · 다음 버튼은 누르지 않고, 캡차를 우회하거나 회원 전용 글을 모으지도 않아요.

## 시작하기

### 실행 파일

1. `커리어원장.exe` 를 열면 브라우저에 앱이 떠요.
2. **설정**에서 취준 폴더를 고르고, AI CLI(`claude` 또는 `gemini`)에 로그인해요.
3. 웹 지원서를 쓰려면 크롬 `chrome://extensions` → 개발자 모드 → **압축해제된 확장 프로그램 로드** → `app/extension` 을 한 번 넣어요.

데이터는 `%LOCALAPPDATA%\SecuritiesJobHelper` 에 저장돼요. 다른 곳을 쓰려면 `SJH_DATA_DIR` 를 지정하세요.

### 소스로

```bash
python -m venv .venv && .venv\Scripts\activate   # macOS·Linux: source .venv/bin/activate
pip install -e ".[dev]"
python -m app.main        # 브라우저가 자동으로 열려요
python -m pytest -q       # kordoc 이 있으면 읽기 누락 비교도 돌아요: npm i -g kordoc
```

<details>
<summary><b>실행 파일 만들기 · 선택 설정</b></summary>

<br>

```bash
pyinstaller packaging/sjh.spec   # → dist/커리어원장/커리어원장.exe
```

- **노션 내보내기**: 공개 통합 OAuth를 쓰려면 `SJH_NOTION_CLIENT_ID` · `SJH_NOTION_CLIENT_SECRET` 환경 변수나 `app/notion_oauth.json`(깃 제외)을 두세요. 토큰은 OS 자격 증명 저장소(keyring)에만 둬요.
- **사람인 공고 모으기**: [사람인 오픈 API](https://oapi.saramin.co.kr/) access-key를 설정에 넣어요.

</details>

<details>
<summary><b>폴더 구조</b></summary>

<br>

```
app/
├─ main.py            앱 시작 · 빈 포트 · 브라우저 열기 · 중복 실행 방지
├─ routes/            화면별 라우트 (Jinja2 + htmx, 실시간은 SSE)
├─ services/
│  ├─ ingest/         자료 읽기 · 폴더 감시
│  ├─ ledger/         중심 장부 · 장부 점검 · 경험 요약 · 직무별 빈 곳
│  ├─ profile/        이력서 항목 · 자격 · 어학
│  ├─ questions/      답변할 질문
│  ├─ postings/       공고 · 자소서 · AI 초안
│  ├─ review/         빠른 검토 · 15인 심사
│  ├─ forms/          DOCX · HWPX 양식 채우기
│  ├─ apply/          웹 지원서 (크롬 확장 백엔드)
│  ├─ notion/         노션 내보내기
│  └─ llm/            CLI 호출 · 캐시 · 사용량
├─ db/migrations/     SQLite 스키마 (새 파일로만 추가)
├─ extension/         크롬 확장 (MV3 옆 패널)
└─ templates/ static/
packaging/            PyInstaller 설정 · 아이콘
tests/                가짜 데이터로만 쓰는 테스트
```

</details>

개발 규칙과 기능별 자세한 동작은 [CLAUDE.md](CLAUDE.md) 에 있어요.

<sub>README의 화면은 모두 가짜 데모 데이터예요.</sub>
