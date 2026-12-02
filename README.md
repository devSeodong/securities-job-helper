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
![AI](https://img.shields.io/badge/AI-Claude%20%C2%B7%20Gemini%20%C2%B7%20Codex%20CLI-D97757)
![Chrome](https://img.shields.io/badge/Chrome-MV3%20extension-4285F4?logo=googlechrome&logoColor=white)

</div>

<br>

<p align="center">
  <img src="docs/images/home.png" width="900" alt="한눈에: 지금 할 일과 경험 현황">
</p>

## 왜 만들었나

취업 준비 자료는 폴더 여기저기 흩어져 있어요. 예전 자소서, 이력서 PDF, 한글 파일, 활동 증명서, 메모 한 줄. 지원할 때마다 그걸 다시 뒤지고, 꼭 하나씩 빼먹어요.

**원장(元帳)** 은 증권사와 회계에서 모든 거래를 빠짐없이 모아 둔 기본 장부예요. 커리어원장은 내 이력과 경험을 그렇게 모아요. 그리고 네 가지만 지켜요.

> **① 한눈에** 경험을 보기 좋게 정리해요 &nbsp;·&nbsp; **② 누락 0** 빠지는 경험이 하나도 없게 &nbsp;·&nbsp; **③ 채우기** 필요한 경험은 질문으로 채우고 &nbsp;·&nbsp; **④ 편하게** 그래서 취업 준비가 편해지게

## 중심 장부

모든 것은 **장부 하나**에서 시작해요. 메뉴마다 따로 정리하는 AI는 없어요. 모든 화면이 이 장부를 보고 고쳐요.

```mermaid
%%{init: {"theme": "base", "themeVariables": {"fontFamily": "Pretendard, Apple SD Gothic Neo, sans-serif", "fontSize": "14px", "lineColor": "#9AA3AF", "primaryTextColor": "#191F28", "edgeLabelBackground": "#FFFFFF"}}}%%
flowchart LR
    subgraph IN["① 모으기"]
        direction TB
        F["📁 취준 폴더<br/>PDF · DOCX · HWP · XLSX<br/>PPTX · 이미지"]
        M["📝 메모 바로 넣기"]
        X["🧩 크롬 확장<br/>공고 · 합격 수기"]
    end
    R["🔍 문단으로 읽기<br/>빠진 글 대조 · 개인 정보 가리기"]
    subgraph P["장부 정리"]
        direction TB
        AI{{"🤖 장부 AI<br/>문단마다 판정"}}
        CK{{"✅ 장부 점검<br/>빠진 줄 · 겹친 카드"}}
        AI --> CK
    end
    L[("📒 중심 장부<br/>이력서 줄 ⇄ 경험 카드")]
    subgraph OUT["② 쓰기"]
        direction TB
        V1["한눈에 · 내 경험 · 이력서 항목"]
        V2["답변할 질문"]
        V3["자소서 초안 · 검토 · 모의 심사"]
        V4["양식 · 웹 지원서 채우기"]
        V5["노션 내보내기"]
    end
    F & M --> R --> AI
    CK --> L
    X --> L
    L --> V1 & V2 & V3 & V4 & V5
    V2 -. 답이 칸으로 .-> L
    V4 -. 직접 적은 값 .-> L

    classDef src fill:#F2F4F6,stroke:#D1D6DB,color:#191F28
    classDef step fill:#FFFFFF,stroke:#B0B8C1,color:#191F28
    classDef ai fill:#FFF4E6,stroke:#F59F00,color:#7A4100
    classDef core fill:#E8F3FF,stroke:#3182F6,stroke-width:2px,color:#1B64DA
    classDef view fill:#FFFFFF,stroke:#3182F6,color:#191F28
    class F,M,X src
    class R step
    class AI,CK ai
    class L core
    class V1,V2,V3,V4,V5 view
    style IN fill:transparent,stroke:#D1D6DB,stroke-dasharray:4 4
    style OUT fill:transparent,stroke:#D1D6DB,stroke-dasharray:4 4
    style P fill:#FFFBF5,stroke:#FFD8A8
```

- **이력서 표준표**: 사람인 · 잡코리아 · 대기업 · NCS 공개 양식을 합친 **대분류 19개, 묶음 약 290개**. 학력부터 수상, 교육, 보유 기술까지 모두 이 틀에 들어가요.
- **문단 단위 판정**: 모든 문단이 「어느 줄의 근거」이거나 「이력 아님(이유)」 중 하나로 판정돼요. 답에서 빠진 문단은 다시 보내요.
- **누락 0**: 한 경험이 여러 칸에 들어가면 칸마다 줄을 만들어요(해커톤 → 해커톤 + 수상). 어디에도 안 맞으면 「추가 경험」으로 넣어요. 다 읽은 뒤 한 번 더 점검해요.
- **내가 고친 건 그대로**: 직접 고친 줄과 지운 줄은 다시 정리해도 건드리지 않아요.

<table>
  <tr>
    <td width="50%"><img src="docs/images/experiences.png" alt="내 경험"></td>
    <td width="50%"><img src="docs/images/resume.png" alt="이력서 항목"></td>
  </tr>
  <tr>
    <td align="center"><b>내 경험</b> · 기간 · 분류 · 성과 숫자 · 채울 칸을 장부 표로</td>
    <td align="center"><b>이력서 항목</b> · 표준표 대분류별로 채운 장부</td>
  </tr>
</table>

## 무엇을 하나

| 기능 | 하는 일 |
| --- | --- |
| **한눈에** | 앱을 켜면 처음 보는 화면. 마감 가까운 공고, 답할 질문, 채울 칸 많은 경험을 급한 순서로 보여 줘요. |
| **자료 읽기** | 폴더를 지켜보다 파일이 생기거나 바뀌면 다시 읽어요. HWP는 판독기 두 개로 읽고, 이미지는 OCR 해요. 메모는 앱에서 바로 적어 넣어요. |
| **내 경험 · 이력서 항목** | 경험 카드와 이력서 줄이 서로 묶여 있어요. 한쪽에만 있는 것은 짚어 주고, ⭐ 즐겨찾기한 줄은 지원서에 먼저 들어가요. |
| **답변할 질문** | 카드의 빈 칸마다 질문 하나. 아는 것만 답하면 그 칸에 들어가요. AI를 부르지 않아요. |
| **공고** | 주소 · 붙여 넣기 · 크롬 확장으로 넣으면 요건 카드로 요약해요. 빠진 칸은 직접 고칠 수 있어요. 사람인 오픈 API로 새 공고도 찾아요. |
| **회사 분석** | 「기업 분석」은 DART 재무제표 · 직원 · 주주 · 배당과 주가를 앱이 직접 계산해 차트로 보여 주고(연간 · 분기, 기간 고르기, PDF 저장), 경제지 · 자본시장 기사와 AI 키워드 · 면접 질문을 한 화면에 모아요. 「SWOT」은 따로 정리하고, 최근 30일 소식은 채팅처럼 옆에 떠요. 합격 수기도 회사 옆에 모아요. |
| **자소서** | 문항마다 경험을 겹치지 않게 나눠 초안을 써요. 문장마다 근거를 달고, 모르는 사실은 지어내지 않고 물어요. 구절을 드래그해 피드백을 달면 그 부분만 고쳐 써요. |
| **모의 심사** | 2~15명의 심사위원이 여러 모델로 역할을 나눠 읽고, 서로 반박하고, 남은 지적만 고쳐요. 실시간으로 흘러나와요. |
| **양식 채우기** | 회사 DOCX · HWPX(HWP는 변환) 지원서 양식의 표 칸을 찾아 장부 값으로 채워요. |
| **웹 지원서** | 크롬 옆 패널이 지원서 칸을 읽고 하나씩 채워요. 동의 · 비밀번호 · 인증 · 제출은 직접 하도록 짚어만 줘요. |
| **그 밖** | 지원 현황, AI 사용량 한도, 쉬운 일은 가벼운 모델로, 노션 내보내기, 백업, 밝게 · 어둡게. |

### 자소서 한 문항이 나오기까지

```mermaid
%%{init: {"theme": "base", "themeVariables": {"fontFamily": "Pretendard, Apple SD Gothic Neo, sans-serif", "fontSize": "14px", "lineColor": "#9AA3AF", "primaryTextColor": "#191F28", "edgeLabelBackground": "#FFFFFF"}}}%%
flowchart LR
    P["📰 공고 요건 카드<br/>+ 🏢 회사 분석"] --> S{{"경험 나누기<br/>문항마다 겹치지 않게"}}
    S --> D{{"초안<br/>문장마다 근거"}}
    D -- "모르는 사실" --> Q["❓ 빈 자리 질문"]
    Q -- "답" --> D
    D --> R{{"빠른 검토<br/>점수 · 고칠 곳"}}
    R --> J{{"모의 심사<br/>지적 → 반박 → 판정"}}
    J --> F["✅ 고친 문장 고르기<br/>새 버전으로 저장"]
    F -. "드래그 피드백" .-> D

    classDef src fill:#F2F4F6,stroke:#D1D6DB,color:#191F28
    classDef ai fill:#FFF4E6,stroke:#F59F00,color:#7A4100
    classDef me fill:#E8F3FF,stroke:#3182F6,color:#1B64DA
    class P src
    class S,D,R,J ai
    class Q,F me
```

<sub>주황은 AI가 하는 일, 파랑은 내가 고르는 일이에요. 같은 입력이면 AI를 다시 부르지 않아요.</sub>

<table>
  <tr>
    <td width="50%"><img src="docs/images/essay.png" alt="자소서 편집기"></td>
    <td width="50%"><img src="docs/images/company.png" alt="기업 분석"></td>
  </tr>
  <tr>
    <td align="center"><b>자소서</b> · 쓰기 → 빠른 검토 → 모의 심사 → 마무리</td>
    <td align="center"><b>기업 분석</b> · DART 숫자로 그린 차트와 최근 30일 소식</td>
  </tr>
  <tr>
    <td width="50%"><img src="docs/images/posting.png" alt="공고 요건 카드"></td>
    <td width="50%"><img src="docs/images/questions.png" alt="답변할 질문"></td>
  </tr>
  <tr>
    <td align="center"><b>공고</b> · 요건 카드와 회사 분석 키워드</td>
    <td align="center"><b>답변할 질문</b> · 아는 것만 답하면 장부로</td>
  </tr>
  <tr>
    <td width="50%"><img src="docs/images/panel_live.png" alt="모의 심사 실시간 토론"></td>
    <td width="50%"><img src="docs/images/panel.png" alt="모의 심사 결과"></td>
  </tr>
  <tr>
    <td align="center"><b>모의 심사</b> · 심사위원 15명이 지적하고 서로 반박해요</td>
    <td align="center"><b>심사 결과</b> · 남은 지적마다 고친 문장이나 물어볼 것 하나</td>
  </tr>
</table>

<table>
  <tr>
    <td width="34%" valign="top"><img src="docs/images/extension.png" alt="크롬 확장 패널"></td>
    <td valign="top">
      <b>크롬 확장 패널</b><br><br>
      지금 보는 지원서 화면을 읽고 칸마다 <b>앱이 채울 칸</b>(파랑)과 <b>직접 할 칸</b>(주황)을 나눠요.<br><br>
      「차례대로 하기」를 누르면 커서를 옮기며 하나씩 넣고, 동의 · 비밀번호 · 파일 · 제출은 짚어만 줘요.<br><br>
      지원서에 직접 적은 값은 다시 장부로 돌아와 다음 지원서에 쓰여요.
    </td>
  </tr>
</table>

## 내 자료는 내 PC에만

- **로컬 실행**: 서버는 `127.0.0.1` 에만 떠요. 자료와 장부는 모두 내 PC의 데이터 폴더에 있어요.
- **가린 글만 AI로**: 연락처 · 주민번호 · 주소는 보내기 전에 가려요.
- **내 구독, 공식 CLI**: AI는 내가 로그인한 [Claude Code](https://docs.claude.com/en/docs/claude-code) · [Gemini CLI](https://github.com/google-gemini/gemini-cli) · [Codex CLI](https://github.com/openai/codex)(ChatGPT 계정) 를 불러 써요. 앱은 로그인 정보나 토큰을 받지도 보관하지도 않아요.
- **같은 입력이면 다시 안 불러요**: 응답 캐시와 월간 호출 한도가 있어요.
- **대신 누르지 않아요**: 원본 파일은 읽기만 해요. 비밀번호 칸은 읽지도 채우지도 않아요. 동의 · 제출 · 다음 버튼은 누르지 않고, 캡차를 우회하거나 회원 전용 글을 모으지도 않아요.

## 시작하기

### 실행 파일

1. `커리어원장.exe` 를 열면 브라우저에 앱이 떠요.
2. **설정**에서 취준 폴더를 고르고, AI CLI(`claude` · `gemini` · `codex` 중 하나 이상)에 로그인해요.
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
│  ├─ dashboard.py    한눈에
│  ├─ stories.py      합격 수기
│  ├─ profile/        이력서 항목 · 자격 · 어학
│  ├─ questions/      답변할 질문
│  ├─ postings/       공고 · 자소서 · AI 초안 · 글자 수 맞추기
│  ├─ company/        회사 분석(SWOT) · 뉴스 · DART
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

<sub>README의 화면은 모두 가짜 데모 데이터예요.</sub>
