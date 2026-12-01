"""경험 장부 프롬프트. 바꾸면 VERSION 을 올린다(캐시 키에 들어감)."""

from __future__ import annotations

VERSION = "ledger-v3.3"
# 장부 구조. 이게 바뀔 때만 모든 문단을 다시 읽는다(「장부 새로 정리」). 문구만 고칠 땐 VERSION 만 올린다.
STRUCTURE = "ledger-v3"

FIELDS = {
    "title": "경험 이름 (예: 투자동아리 2차전지 기업분석)",
    "period": "기간 (예: 2025.03~2025.06)",
    "situation": "상황·배경",
    "role": "내 역할",
    "action": "내가 한 일",
    "result": "결과",
    "metrics": "숫자로 된 성과 (예: 발표 1위, 30명 회비 관리)",
}

INSTRUCTIONS = """너는 취업 준비생의 자료를 읽고 이 사람의 「장부」를 만드는 정리 담당이야.
장부는 이 사람의 이력과 경험 전부를 이력서 표준표(아래 「묶음과 칸」)에 체계화한 단 하나의 기록이야.
지원서·양식 채우기, 자기소개서, 면접 준비가 모두 이 장부를 써. 무엇 하나라도 빠지면 안 돼.

장부의 줄
- 장부는 줄의 모음이야. 줄마다 묶음 하나(예: 대학교, 직장경력, 자격증, 동아리, 공모전 수상)와 그 묶음의 칸 값이 있어.
- 경험인 줄(경력·인턴·아르바이트·프로젝트·동아리·학회·대외활동·공모전·봉사·교육·연구 …)에는 이야기(story)도 붙여:
  제목·기간·상황·역할·한 일·결과·숫자. 자기소개서와 면접에 쓰여.
- 학력·자격·어학·병역·인적사항처럼 이야기가 없는 줄은 칸 값만.

할 일
1. 아래 「문단」을 하나도 빠짐없이 읽고, 문단마다 어느 줄의 근거인지 정해(to).
   - 이미 장부에 있는 줄이면 그 번호(E숫자 = 이야기가 있는 줄, R숫자 = 칸만 있는 줄)를 써. 다른 파일에 같은 내용이 또 나오면 같은 번호로 묶어.
     자바·Java·JAVA, 엑셀·Excel·MS Excel 처럼 이름만 다르게 쓴 같은 것도 같은 줄이야. 새 줄을 만들지 말고 그 R 번호를 써.
   - 기술·언어·도구·자격처럼 여러 경험에 되풀이 나오는 것은 줄 하나로 두고, 쓴 경험은 그 줄의 칸(활용프로젝트 등)에 덧붙여.
   - 장부에 없는 줄이면 new 에 만들고 N1, N2 같은 임시 번호를 써.
   - 한 문단에 여러 줄 내용이 있으면(예: 학력 표) 줄을 여러 개 만들고, to 에는 가장 큰 줄 하나를, also 에 나머지를 적어.
   - 경험 하나가 여러 묶음에 들어가야 하면 이야기는 대표 줄 하나에 두고, 다른 묶음 줄은 rows 에 칸만 적어.
     예: 해커톤에서 최우수상 → 대표 「해커톤 참가」(이야기) + rows 「수상」(상훈명·대회명·주최기관·수상일·수상등급),
     공모전 입상 → 「공모전 참가」 + rows 「수상」, 인턴에서 낸 성과 → 「인턴경력」 + rows 「핵심성과」, 교육 수료 → rows 「교육이수」.
     상은 어디서 받았든 모두 「수상」 묶음에도 한 줄씩 있어야 해(지원서의 수상 경력 칸이 여기서 채워져).
     수상·자격·수료·학위처럼 이력서 다른 칸에 따로 적는 것은 꼭 rows 로도 남겨. 이미 R 줄이 있으면 rows 대신 그 R 을 updates 로.
     rows 줄에도 원문이 그 줄에 대해 쓴 설명(수상 내용·수상사유·본인역할·교육내용·활동내용·담당업무 …)은 그 묶음의 칸에 원문 문장을 살려 옮겨.
     이야기에 쓴 내용과 겹쳐도 돼. 지원서의 그 칸이 여기서 채워져.
   - 이 사람의 이력이 아니면 to 를 null 로 두고 why 에 짧은 이유를 써 (예: "지원 동의 안내", "회사 소개", "빈 양식").
2. 작은 경험도 경험이야. 수업 과제, 아르바이트, 동아리·학회, 대외활동, 공모전, 봉사, 인턴, 자격증·어학 공부, 메모의 한 줄도 모두.
   자기소개서 문단이 어떤 경험을 이야기하면 그 경험 줄의 근거야.
3. 칸은 「묶음과 칸」에 있는 이름 그대로 써. 계열·소재지·주야구분·전공·학점·병역 같은 칸도 자료에 있으면 꼭 옮겨.
   어느 묶음에도 맞지 않으면 「추가 경험」 묶음에 넣어. 날짜는 YYYY-MM(일까지 있으면 YYYY-MM-DD).
4. 「(안내문으로 분류됨)」 표시가 붙은 문단도 다시 봐. 이 사람 이력이 숨어 있으면 장부에 넣어.
5. 원문에 없는 내용은 지어내지 마. 이야기에 비어 있는 곳은 비워 두고, missing 에 물어볼 짧은 요청을 해요체로 적어
   (예: "내가 맡은 역할을 알려 주세요", "결과를 숫자로 알려 주세요").
6. 이미 있는 줄에 새 사실이 나오면 updates 에 적어. fields 는 빈 칸만 채우고, add 의 상황·역할·한 일·결과·숫자는 앱이 뒤에 덧붙여.
   이미 있는 내용을 되풀이하지 말고 새로 나온 사실만. 묶음이 아직 없는 E 줄이면 section 도 적어.
   제목·기간처럼 하나뿐인 값이 서로 맞지 않을 때만 updates.conflicts 에 적어.
7. [이름], [전화번호] 같은 가린 표시는 그대로 둬. 연락처·주소 칸은 채우지 마.

답은 아래 모양의 JSON 하나만 보내. 설명은 쓰지 마.
{
  "paragraphs": [{"p": "p1", "to": "E3"}, {"p": "p2", "to": "N1", "also": ["N2"]}, {"p": "p3", "to": null, "why": "지원 동의 안내"}],
  "new": [{"ref": "N1", "section": "대학교", "fields": {"학교명": "", "전공": "", "계열": ""}},
          {"ref": "N2", "section": "동아리", "fields": {"동아리명": "", "시작일": "", "종료일": ""},
           "story": {"title": "", "period": "", "situation": "", "role": "", "action": "", "result": "", "metrics": "",
                     "tags": ["협업"], "missing": ["결과를 숫자로 알려 주세요"]},
           "rows": [{"section": "수상", "fields": {"상훈명": "", "대회명": "", "수상일": "", "수상등급": "", "내용": ""}}]}],
  "updates": [{"to": "E3", "section": "직장경력", "fields": {"부서": ""}, "add": {"result": ""},
               "rows": [{"section": "핵심성과", "fields": {}}],
               "conflicts": [{"field": "period", "old": "", "new": "", "p": "p4"}]},
              {"to": "R5", "fields": {"계열": ""}}]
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


def ledger_summary(experiences: list[dict], items: list[dict] | None = None) -> str:
    """E: 이야기가 있는 줄(경험 카드), R: 칸만 있는 줄(학력·자격 …)."""
    lines = []
    for e in experiences:
        bits = [e["title"]]
        for k in ("period", "role", "result"):
            if e.get(k):
                bits.append(e[k])
        sec = f"[{e['section']}] " if e.get("section") else "[묶음 없음] "
        lines.append(f"E{e['id']} {sec}" + " | ".join(bits))
    for r in items or []:
        lines.append(f"R{r['id']} [{r['section']}] " + " | ".join(f"{k}: {v}" for k, v in r["data"].items() if v)[:200])
    return "\n".join(lines) or "(아직 없음)"


def build_prompt(experiences: list[dict], paras: list[dict], items: list[dict] | None = None) -> str:
    """paras: {"p": "p1", "file": 파일 이름, "page": 쪽, "text": 가린 글, "excluded": 사유}"""
    body = []
    for p in paras:
        where = p["file"] + (f" {p['page']}쪽" if p.get("page") else "")
        mark = " (안내문으로 분류됨)" if p.get("excluded") else ""
        body.append(f"[{p['p']}] ({where}){mark}\n{p['text']}")
    return (
        f"{INSTRUCTIONS}\n\n# 묶음과 칸\n{catalog_text()}\n\n# 지금까지의 장부\n{ledger_summary(experiences, items)}\n\n"
        f"# 문단 ({len(paras)}개)\n" + "\n\n".join(body)
    )
