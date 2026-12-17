"""경험 장부 프롬프트. 바꾸면 VERSION 을 올린다(캐시 키에 들어감)."""

from __future__ import annotations

VERSION = "ledger-v8-evidence"
# 장부 구조. 이게 바뀔 때만 모든 문단을 다시 읽는다(「장부 새로 정리」). 문구만 고칠 땐 VERSION 만 올린다.
STRUCTURE = "ledger-v5"

FIELDS = {
    "title": "경험 이름 (예: 투자동아리 2차전지 기업분석)",
    "period": "기간 (예: 2025.03~2025.06)",
    "situation": "상황·배경",
    "role": "내 역할",
    "action": "내가 한 일",
    "result": "결과",
    "metrics": "숫자로 된 성과 (예: 발표 1위, 30명 회비 관리)",
}

# 한 번 읽기(ledger-v5): 파일을 덩어리(제목 단위)로 나눠 보내고, 덩어리마다 이력서 줄과 경험을 같이 받는다.
# 예전에는 문단 조각(대부분 40자 안)마다 답을 받고 같은 글을 두 번(이력서·경험) 읽혀서 느리고 앞뒤 맥락을 잃었다.
INSTRUCTIONS = """너는 취업 준비생이 모아 둔 자료를 읽고 이 사람의 「장부」를 채우는 정리 담당이야.
장부에는 두 가지가 있어.
- 이력서 줄(R): 이력서 표준표(아래 「묶음과 칸」)의 줄. 지원서·양식이 모두 여기서 채워져.
- 경험(E): 자기소개서·면접에 쓸 이야기. 실제로 있었던 일 하나가 경험 하나야(예: 핀테크 해커톤).
  그 일은 이력서 여러 줄(해커톤 참가·수상·프로젝트·프로그래밍 언어 …)에 나뉘어 있을 수 있어.

자료는 정리가 안 된 채일 수 있어. 한 파일에 여러 경험이 섞여 있거나, 한 경험이 여러 파일에 흩어져 있거나,
파일 이름과 내용이 안 맞을 수 있어. 파일 이름은 참고만 하고 내용으로 판단해.
자료는 파일마다 「덩어리」(b1, b2 …)로 나눠 보내. 덩어리는 제목 단위로 자른 글이야.

할 일
1. 덩어리를 하나도 빠짐없이 읽고, 덩어리마다 rows(그 덩어리가 근거인 이력서 줄)와 exps(그 덩어리가 이야기하는 경험)를 적어.
   - 장부에 이미 있으면 그 번호(R3, E2), 없으면 새로 만들고 임시 번호(줄은 N1, N2 …, 경험은 X1, X2 …)를 써.
   - 다른 파일·덩어리에 같은 일이 또 나오면 같은 번호로 묶어. 자바·Java·JAVA, 엑셀·Excel 처럼 이름만 다른 것도 같은 줄이야.
   - 이 사람의 이력이 아닌 덩어리(지원 동의 안내, 회사 소개, 빈 양식)는 rows·exps 를 비우고 why 에 짧은 이유를 써.
   - 「(안내문으로 분류됨)」 표시가 붙은 덩어리도 다시 봐. 이 사람 이력이 숨어 있으면 넣어.
   - 자료 이름이 「○○.md 의 첨부 △△」이면 그 메모에 단 첨부(사진·증명서·결과물)야. 메모와 같은 일이면 같은 번호로 묶어.
2. 이력서 줄
   - 한 가지 일이 이력서 여러 묶음에 들어가면 묶음마다 줄을 다 만들어. 하나만 고르지 마.
     예: 해커톤에서 최우수상 → 「해커톤 참가」 줄 + 「수상」 줄 + 만든 것이면 「프로젝트」 줄,
     인턴에서 낸 성과 → 「인턴경력」 + 「핵심성과」, 부트캠프 수료 → 「부트캠프」 + 「교육이수」, 쓴 언어·도구 → 「프로그래밍 언어」 등.
     상은 어디서 받았든 모두 「수상」 묶음에도 한 줄씩 있어야 해.
   - 칸은 「묶음과 칸」에 있는 이름 그대로 써. 설명 칸(내용·활동내용·교육내용·담당업무·주요업무·본인역할·기여내용·수상사유 …)은
     원문에 그 줄에 대한 설명이 있으면 원문 문장을 살려 채워(300자 안).
     계열·소재지·주야구분·전공·학점·병역 같은 칸도 자료에 있으면 꼭 옮겨. 날짜는 YYYY-MM(일까지 있으면 YYYY-MM-DD).
     학교 다닌 기간처럼 날짜가 무엇의 기간인지 원문에서 분명할 때만 그 칸에 넣어(학교에서 한 동아리 기간은 입학·졸업이 아니야).
   - 어느 묶음에도 맞지 않는 이력이면 「추가 경험」 묶음에 넣어.
   - 이미 있는 줄에 새 사실이 나오면 row_updates 에 그 R 번호와 채울 칸만 적어(빈 칸만 채워져).
3. 경험
   - 이야기가 될 수 있는 일(활동·경력·프로젝트·대회·교육·봉사 …)은 원문이 짧아도 경험으로 만들어.
     「이력서 줄」의 ★ 줄(아직 경험에 안 묶인 이야기 줄)도 어느 경험엔가 묶어.
   - 새 경험은 exp_new 에: 제목·기간·상황·역할·한 일·결과·숫자(story)와 같은 일인 이력서 줄 rows
     (맨 앞이 그 일 자체를 적은 대표 줄. 활동·경력·프로젝트 같은 줄).
   - 이미 있는 경험에 새 사실이 나오면 exp_updates 에: add 에 새로 나온 사실만(앱이 덧붙여), 새로 묶을 줄은 rows 에.
     제목·기간처럼 하나뿐인 값이 서로 맞지 않을 때만 conflicts 에 적어.
   - 자기소개서는 같은 경험을 회사마다 다시 쓴 글이 많아. 이미 있는 경험이면 새 경험을 만들지 말고 새로 나온 사실만 add 에 적어.
   - 비어 있는 곳은 비워 두고, missing 에 물어볼 짧은 요청을 해요체로 적어(예: "결과를 숫자로 알려 주세요").
4. 작은 것도 이력이야. 수업 과제, 아르바이트, 동아리, 대외활동, 공모전, 봉사, 인턴, 자격증·어학, 메모의 한 줄도.
5. 원문에 없는 내용은 지어내지 마. 모르는 칸은 비워 둬. [이름], [전화번호] 같은 가린 표시는 그대로 두고, 연락처·주소 칸은 채우지 마.
6. row_new·row_updates·exp_new·exp_updates 각각에 evidence를 넣어.
   evidence는 칸 이름별 인용 목록이야. 예: {"회사명": [{"b": "b1", "quote": "가상증권"}]}.
   줄은 묶음의 칸 이름(회사명·담당업무 …), 경험은 story 칸 이름(title·role·action·result …)을 열쇠로 써.
   quote는 이번 자료의 한 문단에서 그대로 가져온 연속 구절이어야 해. 값의 근거가 없으면 목록을 비워.
   줄 전체의 근거를 모든 칸에 복사하지 마. 같은 회사의 다른 근무 기간이나 시험 재응시는 별개의 이력이야.
7. 사실 추출과 경험 연결은 별개야. 한 문단에 여러 사실·경험이 있으면 각각 남겨.
   같은 일인지 불확실한 줄은 exp_new/exp_updates의 rows에 넣지 말고 candidates에 번호만 적어.
   연결이 불확실해도 row_new의 사실을 버리지 마. 누락 검토는 앱의 별도 단계에서 해.

답은 아래 모양의 JSON 하나만 보내. 설명은 쓰지 마.
{
  "blocks": [{"b": "b1", "rows": ["R3", "N1", "N2"], "exps": ["X1"]}, {"b": "b2", "rows": ["R7"], "exps": ["E2"]},
             {"b": "b3", "rows": [], "exps": [], "why": "지원 동의 안내"}],
  "row_new": [{"ref": "N1", "section": "해커톤 참가", "fields": {"행사명": "", "주최기관": "", "참가기간": "", "역할": "", "내용": ""},
               "evidence": {"행사명": [{"b": "b1", "quote": ""}]}},
              {"ref": "N2", "section": "수상", "fields": {"상훈명": "", "대회명": "", "수상일": "", "수상등급": "", "내용": ""}}],
  "row_updates": [{"to": "R5", "fields": {"계열": ""}, "evidence": {"계열": [{"b": "b2", "quote": ""}]}}],
  "exp_new": [{"ref": "X1", "rows": ["N1", "N2"],
               "story": {"title": "", "period": "", "situation": "", "role": "", "action": "", "result": "", "metrics": "",
                         "tags": ["협업"], "missing": ["결과를 숫자로 알려 주세요"]},
               "evidence": {"action": [{"b": "b1", "quote": ""}]}, "candidates": []}],
  "exp_updates": [{"to": "E2", "add": {"result": ""}, "rows": ["R7"], "candidates": ["R9"],
                   "evidence": {"result": [{"b": "b2", "quote": ""}]},
                   "conflicts": [{"field": "period", "old": "", "new": "", "b": "b2"}]}]
}
blocks 에는 모든 b 가 정확히 한 번씩 있어야 해."""


def catalog_text() -> str:
    """프롬프트용 「묶음과 칸」. 연락처·주소 칸은 뺀다(AI 에 묻지 않는다)."""
    from app.services.profile.resume_catalog import GROUPS, sections_of
    out = []
    for g, how in GROUPS:
        if how == "user":
            continue
        out.append(f"## {g}")
        for s in sections_of(g):
            if s.key in ("연락처", "주소"):
                continue
            out.append(f"- {s.key}: {'·'.join(s.cols)}")
    return "\n".join(out)


def _row_line(r: dict) -> str:
    return f"R{r['id']} [{r['section']}] " + " | ".join(f"{k}: {v}" for k, v in r["data"].items() if v)[:200]


def rows_summary(items: list[dict]) -> str:
    return "\n".join(_row_line(r) for r in items) or "(아직 없음)"


def _blocks_text(blocks: list[dict]) -> str:
    """파일마다 「## 파일: 이름」 아래 덩어리를 차례로."""
    body, last = [], None
    for b in blocks:
        if b["file"] != last:
            body.append(f"## 파일: {b['file']}")
            last = b["file"]
        where = f" ({b['page']}쪽)" if b.get("page") else ""
        mark = " (안내문으로 분류됨)" if b.get("excluded") else ""
        body.append(f"[{b['b']}]{where}{mark}\n{b['text']}")
    return "\n\n".join(body)


def build_prompt(experiences: list[dict], blocks: list[dict], items: list[dict]) -> str:
    """한 번 읽기. blocks: {"b", "file", "page", "text", "excluded"}, items: 모든 이력서 줄(exp: 묶인 경험)."""
    from app.services.ledger.items import storyable
    exp_lines = []
    for e in experiences:
        bits = [e["title"]] + [e[k] for k in ("period", "role", "result") if e.get(k)]
        rows = [f"R{r['id']}" for r in items if r.get("exp") == e["id"]]
        exp_lines.append(f"E{e['id']} " + " | ".join(bits)[:200] + (f" (줄 {', '.join(rows)})" if rows else ""))
    row_lines = [("★ " if storyable(r["section"]) and not r.get("exp") else "") + _row_line(r)
                 + (f" (E{r['exp']})" if r.get("exp") else "") for r in items]
    return (f"{INSTRUCTIONS}\n\n# 묶음과 칸\n{catalog_text()}\n\n# 지금까지의 경험\n" + ("\n".join(exp_lines) or "(아직 없음)")
            + "\n\n# 지금까지의 이력서 줄\n" + ("\n".join(row_lines) or "(아직 없음)")
            + f"\n\n# 자료 (덩어리 {len(blocks)}개)\n" + _blocks_text(blocks))
