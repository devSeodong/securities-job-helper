# 장부에서 지원서까지

같은 질문을 찾는 일과 같은 이력을 찾는 일은 기준이 다르다. 예를 들어 두 회사의 ‘담당 업무’와 ‘주요 수행업무’는 같은 열에 연결하되, 같은 증권사에 두 번 입사했다면 두 줄로 남긴다.

## 코드를 읽는 순서

| 질문 | 시작점 | 책임 |
| --- | --- | --- |
| 자료에서 어떤 줄을 만들었나? | [ledger/update.py](../app/services/ledger/update.py) · _apply | AI 응답의 임시 번호를 실제 행과 카드에 연결 |
| 값 하나의 근거는 무엇인가? | [ledger/evidence.py](../app/services/ledger/evidence.py) | 마스킹 문단의 인용 위치·직접 수정·답변, 현재 값과 과거 값 구분 |
| 경험 연결이 불확실한가? | [ledger/extraction.py](../app/services/ledger/extraction.py) · [ledger/links.py](../app/services/ledger/links.py) | 응답 입력 정리와 연결 후보 검토를 분리 |
| 다른 표현으로 경험을 찾을 수 있나? | [ledger/search.py](../app/services/ledger/search.py) | 질문 사전의 동의어와 글자 검색, 근거 없는 결과는 보류 |
| 두 기록을 하나로 보아도 되나? | [profile/identity.py](../app/services/profile/identity.py) | 충돌 검사, 같은 이력 판정, 화면에서만 합쳐 볼 관계 구분 |
| 어떤 정보가 DB에 남나? | [ledger/items.py](../app/services/ledger/items.py) · add, fill, dedupe | 이력 추가, 빈칸 보충, AI 중복 정리 |
| 질문이 어느 열을 가리키나? | [profile/resume_catalog.py](../app/services/profile/resume_catalog.py) · exact_column | 묶음 안의 표준 이름, 등록된 다른 이름, 유일한 동의어 조회 |
| 질문은 어느 줄에 해당하나? | [apply/web.py](../app/services/apply/web.py) · resolve_keys | 기술적 이름, AI 화면 지도, 문서 양식 규칙, 묶음과 반복 순서로 키 결정 |
| 실제로 어떤 값을 넣나? | [profile/resume.py](../app/services/profile/resume.py) · rows_of, value | 관련 분류를 조회하고 숨김, 정렬, 현재 화면에서 따로 묻는 분류를 반영 |
| 입력이 실패했나? | [panel.js](../app/extension/panel.js) · finish | 재조회 후 남은 자동 입력 칸을 직접 확인 목록에 표시 |
| 직접 고친 값이 저장되나? | [suggestions.js](../app/extension/suggestions.js) → [ext.py](../app/routes/ext.py) · typed | 사용자가 반영한 제안만 처리하고 대상이 바뀌었으면 다시 읽도록 안내 |

## 데이터를 보호하는 경계

- 이름으로 후보를 찾는다. 반복 경력과 시험은 시점이나 식별번호 같은 공통 근거도 필요하다. 자료마다 기간이 다르면 두 기록을 남긴다.
- 한 화면에 모아서 보여 주는 값은 원본을 수정하지 않는다. 작성 완료 요청은 공고 상태만 갱신한다.
- 적은 칸이 원래 장부 줄에 연결되어 있다면 확인한 한 줄만 고친다. 화면 순번은 장부의 고정 ID가 아니다. edit_target은 화면을 읽을 때의 대상과 현재 대상을 비교한다.
- 아직 키가 없는 질문은 확인 후 기존 이름표 학습 경로를 쓴다. 이 경우 현재 장부의 특정 줄로 고정되지 않는다.
- Phase 2·3 저장 기능은 새 마이그레이션 038·039를 쓴다. 예전 줄·카드 근거를 개별 값의 확정 근거로 바꾸지 않는다. 이미 합쳐진 과거 데이터는 자동으로 복원하지 않는다.
- 값별 근거나 연결 검토 기록이 생긴 줄은 다시 읽기에서도 ID를 보존한다. 현재 값과 다른 인용은 과거/다른 값으로 조회하며 직접 고친 칸만 확인 처리한다.
- 화면 지도는 칸 이름뿐 아니라 묶음 제목을 구분한다. 입력 결과의 형식 오류와 선택 미완료는 직접 확인 목록에 남긴다. 재사용하는 날짜 모양에는 개인 값이 없고, 호스트·칸 구조별 검증 결과만 있다.

## 새 지원서가 안 채워질 때

1. 화면 읽기 결과에 칸이 빠졌다면 content.js에서 작은 가상 HTML로 재현한다.
2. 칸이 있지만 질문이 다르게 분류됐다면 fields_from, question_column, resolve_keys를 순서대로 확인한다. 사이트 이름을 조건으로 넣기 전에 다른 표현으로 된 같은 질문과 서술형 자소서 문항을 함께 테스트한다.
3. 키가 맞는데 값이 비었다면 rows_of에서 묶음 변환과 반복 순서를 확인한다. 테스트에는 같은 회사의 다른 경력이나 재응시한 같은 시험을 포함한다.
4. 계획에 값이 있지만 화면에서 사라지면 해당 입력 컨트롤과 이벤트를 확인한다. 재조회로 값이 비었는지는 알 수 있지만 사이트 내부 선택 코드가 저장됐는지까지 보장하지 않는다.

## 확인 명령

    python -m pytest -q tests/test_ledger_identity.py tests/test_extension_panel.py

테스트는 임시 SQLite와 가상 입력값을 쓴다. 패널 테스트는 로컬 Chromium에서 Chrome 확장 API를 대체한다. 배포 폴더를 바꾼 뒤에는 chrome://extensions에서 기존 확장을 다시 로드하고 지원서 탭도 새로고침한다.
