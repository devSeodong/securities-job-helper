"""경험 장부 프롬프트. 바꾸면 VERSION 을 올린다(캐시 키에 들어감)."""

from __future__ import annotations

VERSION = "ledger-v4.1"
STORY_VERSION = "story-v2"
# 장부 구조. 이게 바뀔 때만 모든 문단을 다시 읽는다(「장부 새로 정리」). 문구만 고칠 땐 VERSION 만 올린다.
STRUCTURE = "ledger-v4"

FIELDS = {
    "title": "경험 이름 (예: 투자동아리 2차전지 기업분석)",
    "period": "기간 (예: 2025.03~2025.06)",
    "situation": "상황·배경",
    "role": "내 역할",
    "action": "내가 한 일",
    "result": "결과",
    "metrics": "숫자로 된 성과 (예: 발표 1위, 30명 회비 관리)",
}

# 첫 번째 읽기: 이력서 정리. 이야기는 신경 쓰지 않고 표준표 줄을 빠짐없이, 설명 칸까지 원문으로.
RESUME_INSTRUCTIONS = """너는 취업 준비생의 자료를 읽고 이 사람의 「이력서 장부」를 채우는 정리 담당이야.
이력서 장부는 이 사람의 이력 전부를 이력서 표준표(아래 「묶음과 칸」)의 줄로 적은 기록이야. 지원서·양식이 모두 여기서 채워져.
경험 이야기(자기소개서용)는 다른 담당이 따로 정리하니, 너는 이력서 칸을 빠짐없이 채우는 데만 집중해.

할 일
1. 아래 「문단」을 하나도 빠짐없이 읽고, 문단마다 어느 줄의 근거인지 정해(to).
   - 이미 장부에 있는 줄이면 그 R 번호를 써. 다른 파일에 같은 내용이 또 나오면 같은 번호로 묶어.
     자바·Java·JAVA, 엑셀·Excel 처럼 이름만 다르게 쓴 같은 것도 같은 줄이야.
     자료 이름이 「○○.md 의 첨부 △△」이면 그 메모에 단 첨부(사진·증명서·결과물)야. 메모와 같은 일이면 같은 번호로 묶어.
   - 장부에 없는 줄이면 new 에 만들고 N1, N2 같은 임시 번호를 써.
   - 한 문단에 여러 줄 내용이 있으면 줄을 모두 만들고, to 에는 가장 큰 줄 하나를, also 에 나머지를 적어.
   - 이 사람의 이력이 아니면 to 를 null 로 두고 why 에 짧은 이유를 써 (예: "지원 동의 안내", "회사 소개", "빈 양식").
2. 한 가지 일이 이력서 여러 묶음에 들어가면 묶음마다 줄을 다 만들어. 하나만 고르지 마.
   예: 해커톤에서 최우수상 → 「해커톤 참가」 줄 + 「수상」 줄(상훈명·대회명·주최기관·수상일·수상등급·내용) + 만든 것이면 「프로젝트」 줄,
   인턴에서 낸 성과 → 「인턴경력」 + 「핵심성과」, 부트캠프 수료 → 「부트캠프」 + 「교육이수」, 쓴 언어·도구 → 「프로그래밍 언어」 등.
   상은 어디서 받았든 모두 「수상」 묶음에도 한 줄씩 있어야 해.
3. 칸은 「묶음과 칸」에 있는 이름 그대로 써. 설명 칸(내용·활동내용·교육내용·담당업무·주요업무·본인역할·기여내용·수상사유 …)도
   원문에 그 줄에 대한 설명이 있으면 원문 문장을 살려 채워(300자 안). 지원서의 같은 칸에 그대로 들어가.
   계열·소재지·주야구분·전공·학점·병역 같은 칸도 자료에 있으면 꼭 옮겨. 날짜는 YYYY-MM(일까지 있으면 YYYY-MM-DD).
   어느 묶음에도 맞지 않는 이력이면 「추가 경험」 묶음에 넣어.
4. 작은 것도 이력이야. 수업 과제, 아르바이트, 동아리, 대외활동, 공모전, 봉사, 인턴, 자격증·어학, 메모의 한 줄도.
5. 「(안내문으로 분류됨)」 표시가 붙은 문단도 다시 봐. 이 사람 이력이 숨어 있으면 넣어.
6. 원문에 없는 내용은 지어내지 마. 모르는 칸은 비워 둬.
7. 이미 있는 줄에 새 사실이 나오면 updates 에 그 R 번호와 채울 칸만 적어(빈 칸만 채워져).
8. [이름], [전화번호] 같은 가린 표시는 그대로 둬. 연락처·주소 칸은 채우지 마.

답은 아래 모양의 JSON 하나만 보내. 설명은 쓰지 마.
{
  "paragraphs": [{"p": "p1", "to": "R3"}, {"p": "p2", "to": "N1", "also": ["N2"]}, {"p": "p3", "to": null, "why": "지원 동의 안내"}],
  "new": [{"ref": "N1", "section": "해커톤 참가", "fields": {"행사명": "", "주최기관": "", "참가기간": "", "역할": "", "내용": ""}},
          {"ref": "N2", "section": "수상", "fields": {"상훈명": "", "대회명": "", "수상일": "", "수상등급": "", "내용": ""}}],
  "updates": [{"to": "R5", "fields": {"계열": ""}}]
}
paragraphs 에는 모든 p 가 정확히 한 번씩 있어야 해."""

# 두 번째 읽기: 경험 정리. 같은 문단을 다시 읽고 이야기를 쓰며, 첫 번째 읽기가 만든 이력서 줄 중 같은 일인 줄을 묶는다.
STORY_INSTRUCTIONS = """너는 취업 준비생의 자료를 읽고 이 사람의 「경험」을 정리하는 담당이야. 경험은 자기소개서·면접에 쓰는 이야기야.
이력서 칸은 다른 담당이 이미 채웠어(아래 「이력서 줄」). 너는 이력서에 이미 있든 없든, 경험 이야기를 끝까지 깊게 정리해.

경험과 이력서 줄
- 경험 하나는 실제로 있었던 일 하나야(예: 핀테크 해커톤). 그 일은 이력서 여러 줄(해커톤 참가·수상·프로젝트·프로그래밍 언어 …)에 나뉘어 있을 수 있어.
- 경험마다 rows 에 그 일과 같은 이력서 줄 R 번호를 모두 적어. 줄을 고르는 근거는 같은 일인지야(이름·기간·기관·문단).
  맨 앞 R 이 그 경험의 대표 줄이야(활동·경력·프로젝트처럼 그 일 자체를 적은 줄).
- 아래 「이력서 줄」 중 이야기가 될 수 있는 줄(★ 표시)은 모두 어느 경험엔가 묶여야 해. 원문에 이야기가 짧아도 경험으로 만들어.

할 일
1. 「문단」을 하나도 빠짐없이 읽고, 문단마다 어느 경험의 이야기인지 정해(to: E번호 = 이미 있는 경험, N번호 = 새 경험).
   다른 파일에 같은 일이 또 나오면 같은 번호로 묶어. 경험 이야기가 없는 문단(학력 표·연락처·안내문)은 to 를 null 로.
   자료 이름이 「○○.md 의 첨부 △△」이면 그 메모에 단 첨부(사진·증명서·결과물)야. 메모와 같은 일이면 같은 번호로 묶어.
   문단 옆 [R…] 은 이력서 담당이 그 문단에서 채운 줄이야. 묶을 때 참고해.
2. 새 경험은 new 에: 제목·기간·상황·역할·한 일·결과·숫자(story)와 rows.
3. 이미 있는 경험에 새 사실이 나오면 updates 에: add 에 새로 나온 사실만(앱이 덧붙여), 새로 묶을 줄은 rows 에.
   제목·기간처럼 하나뿐인 값이 서로 맞지 않을 때만 conflicts 에 적어.
4. 원문에 없는 내용은 지어내지 마. 비어 있는 곳은 비워 두고, missing 에 물어볼 짧은 요청을 해요체로 적어
   (예: "내가 맡은 역할을 알려 주세요", "결과를 숫자로 알려 주세요").
5. [이름], [전화번호] 같은 가린 표시는 그대로 둬.

답은 아래 모양의 JSON 하나만 보내. 설명은 쓰지 마.
{
  "paragraphs": [{"p": "p1", "to": "E3"}, {"p": "p2", "to": "N1"}, {"p": "p3", "to": null}],
  "new": [{"ref": "N1", "rows": ["R12", "R15"],
           "story": {"title": "", "period": "", "situation": "", "role": "", "action": "", "result": "", "metrics": "",
                     "tags": ["협업"], "missing": ["결과를 숫자로 알려 주세요"]}}],
  "updates": [{"to": "E3", "add": {"result": ""}, "rows": ["R20"],
               "conflicts": [{"field": "period", "old": "", "new": "", "p": "p4"}]}]
}
paragraphs 에는 모든 p 가 정확히 한 번씩 있어야 해."""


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


def _paras_text(paras: list[dict]) -> str:
    body = []
    for p in paras:
        where = p["file"] + (f" {p['page']}쪽" if p.get("page") else "")
        mark = " (안내문으로 분류됨)" if p.get("excluded") else ""
        rows = f" [{', '.join(p['rows'])}]" if p.get("rows") else ""
        body.append(f"[{p['p']}] ({where}){mark}{rows}\n{p['text']}")
    return "\n\n".join(body)


def build_resume_prompt(paras: list[dict], items: list[dict]) -> str:
    """첫 번째 읽기(이력서 정리). paras: {"p", "file", "page", "text", "excluded"}"""
    return (f"{RESUME_INSTRUCTIONS}\n\n# 묶음과 칸\n{catalog_text()}\n\n# 지금까지의 이력서 장부\n{rows_summary(items)}\n\n"
            f"# 문단 ({len(paras)}개)\n" + _paras_text(paras))


def build_story_prompt(experiences: list[dict], paras: list[dict], items: list[dict]) -> str:
    """두 번째 읽기(경험 정리). items 는 모든 이력서 줄(exp: 묶인 경험, story: 이야기가 될 수 있는 줄)."""
    from app.services.ledger.items import storyable
    exp_lines = []
    for e in experiences:
        bits = [e["title"]] + [e[k] for k in ("period", "role", "result") if e.get(k)]
        rows = [f"R{r['id']}" for r in items if r.get("exp") == e["id"]]
        exp_lines.append(f"E{e['id']} " + " | ".join(bits) + (f" (줄 {', '.join(rows)})" if rows else ""))
    row_lines = [("★ " if storyable(r["section"]) and not r.get("exp") else "") + _row_line(r)
                 + (f" (E{r['exp']})" if r.get("exp") else "") for r in items]
    return (f"{STORY_INSTRUCTIONS}\n\n# 지금까지의 경험\n" + ("\n".join(exp_lines) or "(아직 없음)")
            + "\n\n# 이력서 줄\n" + ("\n".join(row_lines) or "(아직 없음)")
            + f"\n\n# 문단 ({len(paras)}개)\n" + _paras_text(paras))
