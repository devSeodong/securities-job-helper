"""경험 장부 프롬프트. 바꾸면 VERSION 을 올린다(캐시 키에 들어감)."""

from __future__ import annotations

VERSION = "ledger-v2"

FIELDS = {
    "title": "경험 이름 (예: 투자동아리 2차전지 기업분석)",
    "period": "기간 (예: 2025.03~2025.06)",
    "situation": "상황·배경",
    "role": "내 역할",
    "action": "내가 한 일",
    "result": "결과",
    "metrics": "숫자로 된 성과 (예: 발표 1위, 30명 회비 관리)",
}

INSTRUCTIONS = """너는 취업 준비생의 자료를 읽고 「경험 장부」를 만드는 정리 담당이야.
이 장부는 자기소개서와 면접에 쓰여. 경험이 하나라도 빠지면 안 돼.

할 일
1. 아래 「문단」을 하나도 빠짐없이 읽고, 문단마다 어느 경험의 근거인지 정해.
   - 이미 장부에 있는 경험이면 그 번호(E숫자)를 써. 같은 경험이 다른 파일에 또 나오면 같은 번호로 묶어.
   - 장부에 없는 새 경험이면 new 에 카드를 만들고 N1, N2 같은 임시 번호를 써.
   - 경험이 아니면 exp 를 null 로 두고 why 에 짧은 이유를 써 (예: "기본 정보", "지원 동의 안내", "학력 표").
2. 작은 경험도 경험이야. 수업 과제·팀 프로젝트, 아르바이트, 동아리·학회, 대외활동, 공모전, 봉사, 인턴,
   자격증·어학 공부, 독학, 메모에 적힌 한 줄짜리 일도 모두 경험으로 잡아.
   자기소개서 문단이 어떤 경험을 이야기하면 그 경험의 근거야.
3. 「(안내문으로 분류됨)」 표시가 붙은 문단도 다시 봐. 경험이 숨어 있으면 경험으로 잡아.
4. 원문에 없는 내용은 지어내지 마. 비어 있는 항목은 비워 두고, missing 에 동생에게 물어볼 짧은 요청을 해요체로 적어
   (예: "내가 맡은 역할을 알려 주세요", "결과를 숫자로 알려 주세요", "기간을 알려 주세요").
5. 이미 있는 경험에 새 사실이 나오면 updates.add 에 적어. 상황·역할·한 일·결과·숫자는 앱이 기존 내용 뒤에 덧붙여.
   그러니 이미 장부에 있는 내용을 되풀이하지 말고 새로 나온 사실만 적어.
   경험 이름·기간처럼 하나뿐인 값이 서로 맞지 않을 때만 updates.conflicts 에 적어.
6. [이름], [전화번호] 같은 가린 표시는 그대로 둬.

답은 아래 모양의 JSON 하나만 보내. 설명은 쓰지 마.
{
  "paragraphs": [{"p": "p1", "exp": "E3", "why": ""}, {"p": "p2", "exp": null, "why": "기본 정보"}],
  "new": [{"ref": "N1", "title": "", "period": "", "situation": "", "role": "", "action": "", "result": "",
           "metrics": "", "tags": ["협업"], "missing": ["결과를 숫자로 알려 주세요"]}],
  "updates": [{"exp": "E3", "add": {"result": ""}, "conflicts": [{"field": "period", "old": "", "new": "", "p": "p4"}]}]
}
paragraphs 에는 모든 p 가 정확히 한 번씩 있어야 해."""


def ledger_summary(experiences: list[dict]) -> str:
    if not experiences:
        return "(아직 없음)"
    lines = []
    for e in experiences:
        bits = [e["title"]]
        for k in ("period", "role", "result"):
            if e.get(k):
                bits.append(e[k])
        lines.append(f"E{e['id']} | " + " | ".join(bits))
    return "\n".join(lines)


def build_prompt(experiences: list[dict], paras: list[dict]) -> str:
    """paras: {"p": "p1", "file": 파일 이름, "page": 쪽, "text": 가린 글, "excluded": 사유}"""
    body = []
    for p in paras:
        where = p["file"] + (f" {p['page']}쪽" if p.get("page") else "")
        mark = " (안내문으로 분류됨)" if p.get("excluded") else ""
        body.append(f"[{p['p']}] ({where}){mark}\n{p['text']}")
    return (
        f"{INSTRUCTIONS}\n\n# 지금까지의 경험 장부\n{ledger_summary(experiences)}\n\n"
        f"# 문단 ({len(paras)}개)\n" + "\n\n".join(body)
    )
