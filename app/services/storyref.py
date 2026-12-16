"""합격 수기를 자소서에 참고하기(F-30).

- 수기 하나를 AI 1번으로 읽어 문항마다 「무엇을 물었고, 어떤 구성으로, 무엇을 강조했고, 어떤 경험을 썼나」만 뽑는다.
  답 글은 옮겨 받지 않는다(남의 글이라 쓸 일이 없고, 출력이 길어진다). 본문이 바뀔 때만 다시 읽는다.
- 자소서 문항과 수기 문항은 AI 없이 맞춘다: 같은 회사, 같은 문항 종류, 문항 글의 두 글자 조각 겹침.
- 초안·빠른 검토엔 구성·강조점만 넣는다. 수기는 이 사람의 사실이 아니라서 근거로 쓰지 않고, 문장을 베끼지 않게 한다.
  초안 문장이 수기 본문과 길게 겹치면 앱이 「합격 수기와 비슷함」으로 짚는다.
"""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3

from app.services.llm.client import complete_json, pick_provider

VERSION = "story-parse-v1"
MAX_BODY = 14_000        # 수기 글은 이 길이까지만 보낸다
COPY_RUN = 18            # 띄어쓰기를 뺀 글자가 이만큼 똑같이 이어지면 베낀 것으로 본다
SHOW = 3                 # 문항마다 보여 주고 AI 에 넣을 수기 문항 수

KINDS = ("지원 동기", "입사 후 포부", "직무 역량", "협업", "실패·극복", "도전·성취", "성장 과정", "가치관·성격",
         "고객·서비스", "사회 이슈", "기타")
# 자소서 문항 글 → 종류(앞에서부터 처음 맞는 것). AI 가 수기 문항에 붙인 종류와 같은 이름
KIND_RE = (
    ("입사 후 포부", r"입사\s*후|포부|10년\s*후|5년\s*후|커리어\s*(계획|목표)|이루고\s*싶"),
    ("지원 동기", r"지원\s*(한|하게\s*된|하는|하신)?\s*(동기|이유|계기)|지원\s*동기|왜\s*.{0,10}(지원|선택)|관심을\s*갖게"),
    ("실패·극복", r"실패|어려움|난관|극복|위기|좌절|갈등"),
    ("협업", r"협업|협력|팀\s*(워크|활동|프로젝트)|공동|함께"),
    ("고객·서비스", r"고객|서비스\s*정신|민원"),
    ("도전·성취", r"도전|성취|목표를\s*(세우|달성)|성과를\s*(낸|거둔)|주도"),
    ("직무 역량", r"직무|역량|전문성|강점|기술|경험을\s*(바탕|토대)|준비"),
    ("성장 과정", r"성장\s*(과정|배경)|가정|학창|살아\s*온"),
    ("가치관·성격", r"가치관|성격|장단점|장점|단점|신념|좌우명|윤리"),
    ("사회 이슈", r"이슈|사회|트렌드|견해|의견을"),
)

PROMPT = """너는 취업 준비생이 저장해 둔 「합격 수기」 글 하나를 정리하는 담당이야.
수기 글엔 회사·직무·전형 이야기와, 합격한 사람이 낸 자기소개서 문항과 답이 섞여 있어. 글 모양은 제각각이야
(문항이 「1.」「Q.」「[문항]」으로 시작하기도, 표나 이미지 글자로 들어 있기도, 답 없이 문항만 있기도 해).
- 자기소개서 문항을 모두 찾아 items 에 적는다. 면접 질문은 넣지 않는다. 문항이 없으면 items 는 [].
- q: 문항 글 그대로(글자 수 표시는 limit 에 숫자로). kind: 아래 종류 중 하나.
- 답이 글에 있으면: shape 에 답의 구성 한 줄(예: "소제목 + 결론 먼저 + 경험 하나를 문제·행동·결과로 + 직무 연결"),
  points 에 답이 강조한 것 키워드 2~4개(각 12자 안), exp 에 어떤 종류의 경험을 썼는지 한 줄(예: "학회 회계 담당으로 예산 줄인 일").
  답의 문장·표현은 옮기지 않는다. 사람 이름·연락처도 적지 않는다.
- 답이 없으면 shape·exp 는 "", points 는 [].
- tips: 이 수기가 자소서에 대해 준 조언이 있으면 한 줄씩 3개까지(없으면 []).
- company·job·year: 글에 나온 회사·직무·지원 시기(모르면 "").
종류: {kinds}
JSON 하나만 답해:
{{"company": "", "job": "", "year": "", "items": [{{"q": "...", "limit": 700, "kind": "지원 동기", "shape": "...", "points": ["..."], "exp": "..."}}], "tips": ["..."]}}

수기 제목: {title}
수기 글:
{body}
"""


def _hash(body: str) -> str:
    return hashlib.sha256((VERSION + (body or "")).encode("utf-8")).hexdigest()[:16]


def kind_of(text: str) -> str:
    for kind, pat in KIND_RE:
        if re.search(pat, text or ""):
            return kind
    return "기타"


def _clean(data) -> dict:
    if not isinstance(data, dict):
        return {"items": [], "tips": []}
    items = []
    for it in data.get("items") or []:
        if not isinstance(it, dict) or not str(it.get("q") or "").strip():
            continue
        kind = str(it.get("kind") or "").strip()
        q = " ".join(str(it["q"]).split())[:300]
        try:
            limit = int(it.get("limit")) if it.get("limit") else None
        except (TypeError, ValueError):
            limit = None
        items.append({"q": q, "limit": limit, "kind": kind if kind in KINDS else kind_of(q),
                      "shape": " ".join(str(it.get("shape") or "").split())[:160],
                      "points": [str(p).strip()[:16] for p in (it.get("points") or []) if str(p).strip()][:4],
                      "exp": " ".join(str(it.get("exp") or "").split())[:100]})
    return {"company": str(data.get("company") or "").strip()[:60], "job": str(data.get("job") or "").strip()[:60],
            "year": str(data.get("year") or "").strip()[:20], "items": items[:12],
            "tips": [str(t).strip()[:120] for t in (data.get("tips") or []) if str(t).strip()][:3]}


def parsed(row) -> dict | None:
    """저장된 정리(본문이 바뀌었으면 None)."""
    if not row["parsed_json"] or row["parsed_hash"] != _hash(row["body"]):
        return None
    return json.loads(row["parsed_json"])


def parse(conn: sqlite3.Connection, sid: int, provider=None) -> dict:
    """수기 하나를 AI 1번으로 정리해 저장한다. 본문이 그대로면 저장된 것을 돌려준다."""
    row = conn.execute("SELECT * FROM success_stories WHERE id = ?", (sid,)).fetchone()
    if row is None:
        raise KeyError(sid)
    got = parsed(row)
    if got is not None:
        return got
    provider = provider or pick_provider(conn, "story")
    data = _clean(complete_json(conn, provider, "story_parse", VERSION, PROMPT.format(
        kinds=", ".join(KINDS), title=row["title"] or "", body=(row["body"] or "")[:MAX_BODY])))
    conn.execute("UPDATE success_stories SET parsed_json = ?, parsed_hash = ? WHERE id = ?",
                 (json.dumps(data, ensure_ascii=False), _hash(row["body"]), sid))
    if not row["company"] and data["company"]:
        conn.execute("UPDATE success_stories SET company = ? WHERE id = ?", (data["company"], sid))
    conn.commit()
    return data


def unparsed(conn, company: str | None = None) -> list[int]:
    """아직 정리 안 한(또는 본문이 바뀐) 수기. company 를 주면 그 회사 수기만."""
    from app.services import stories
    ids = [s["id"] for s in stories.all_stories(conn, company)] if company else \
        [r[0] for r in conn.execute("SELECT id FROM success_stories ORDER BY id DESC")]
    out = []
    for sid in ids:
        r = conn.execute("SELECT body, parsed_json, parsed_hash FROM success_stories WHERE id = ?", (sid,)).fetchone()
        if r and parsed(r) is None:
            out.append(sid)
    return out


def _grams(text: str) -> set[str]:
    from app.services.postings.essays import _grams as g
    return g(text)


def matches(conn: sqlite3.Connection, company: str | None, qtext: str, limit: int = SHOW) -> list[dict]:
    """이 자소서 문항과 닮은 수기 문항(AI 없음). 같은 회사 > 같은 종류 > 문항 글 겹침 순."""
    from app.services.company import swot
    key = swot.key(conn, company) if company else None
    kind, qg = kind_of(qtext), _grams(qtext)
    out = []
    for r in conn.execute("SELECT id, title, company, body, parsed_json, parsed_hash FROM success_stories"):
        data = parsed(r)
        if not data:
            continue
        same_co = bool(key and r["company"] and swot.key(conn, r["company"]) == key)
        for it in data["items"]:
            ig = _grams(it["q"])
            overlap = len(qg & ig) / max(1, min(len(qg), len(ig)))
            same_kind = it["kind"] == kind and kind != "기타"
            if not same_kind and overlap < 0.35:
                continue
            if not (it["shape"] or it["points"]) and not same_co:
                continue                      # 답이 없는 다른 회사 문항은 볼 게 없다
            score = 3 * same_co + 2 * same_kind + overlap + 0.5 * bool(it["shape"])
            out.append({**it, "sid": r["id"], "title": r["title"], "company": r["company"] or data["company"],
                        "job": data["job"], "year": data["year"], "same_co": same_co, "score": score,
                        "tips": data["tips"]})
    out.sort(key=lambda x: -x["score"])
    return out[:limit]


def wanted(conn, q, company: str | None) -> bool:
    """동생이 정했으면 그대로, 아니면 같은 회사 수기에 닮은 문항이 있을 때만 켠다."""
    v = q["use_stories"] if "use_stories" in q.keys() else None
    if v is not None:
        return bool(v)
    return any(m["same_co"] for m in matches(conn, company, q["text"] or ""))


def prompt_lines(conn, company: str | None, q, review: bool = False) -> list[str]:
    """켠 문항이면 닮은 수기 문항의 구성·강조점(근거 아님). AI 호출 없음."""
    if not wanted(conn, q, company):
        return []
    ms = [m for m in matches(conn, company, q["text"] or "") if m["shape"] or m["points"]]
    if not ms:
        return []
    head = ("합격 수기에서 본 비슷한 문항 (비교용: 구성·강조점이 크게 다르면 짚어도 돼. 사실 확인 기준은 아님):" if review else
            "합격 수기에서 본 비슷한 문항 (다른 사람 이야기야. 사실 근거(src)로 쓰지 말고, 문장·표현을 옮기지 마. "
            "어떤 구성으로 무엇을 강조했는지만 참고해서 「쓸 경험」으로 이 지원자의 글을 써):")
    lines = [head]
    for m in ms:
        who = " ".join(x for x in (m["company"], m["job"], m["year"]) if x)
        lines.append(f"- [{who or '수기'}] 문항: {m['q'][:120]}")
        if m["shape"]:
            lines.append(f"  구성: {m['shape']}")
        if m["points"]:
            lines.append(f"  강조: {', '.join(m['points'])}")
        if m["exp"] and not review:
            lines.append(f"  쓴 경험의 종류: {m['exp']}")
    tips = list(dict.fromkeys(t for m in ms if m["same_co"] for t in m["tips"]))[:3]
    if tips and not review:
        lines.append("  수기의 조언: " + " / ".join(tips))
    return lines


def _flat(text: str) -> str:
    return re.sub(r"[\s\W_]+", "", text or "")


def copied(conn, sentences: list[str], sids: list[int] | None = None) -> set[int]:
    """수기 본문과 띄어쓰기·기호를 빼고 COPY_RUN 글자 넘게 똑같이 이어지는 문장 번호."""
    rows = conn.execute("SELECT body FROM success_stories" + (
        f" WHERE id IN ({','.join('?' * len(sids))})" if sids else ""), tuple(sids or ())).fetchall()
    if not rows:
        return set()
    shingles = set()
    for (body,) in rows:
        b = _flat(body)
        shingles |= {b[i:i + COPY_RUN] for i in range(0, max(0, len(b) - COPY_RUN + 1))}
    out = set()
    for n, s in enumerate(sentences):
        f = _flat(s)
        if any(f[i:i + COPY_RUN] in shingles for i in range(0, max(0, len(f) - COPY_RUN + 1))):
            out.add(n)
    return out


def view(conn, company: str | None, q) -> dict:
    """편집기 「합격 수기 참고」 카드."""
    from app.services import stories
    mine = stories.all_stories(conn, company) if company else []
    todo = unparsed(conn, company) if company else []
    return {"rest": [i for i in unparsed(conn) if i not in todo],"company": company or "", "on": wanted(conn, q, company), "auto": q.get("use_stories") is None,
            "matches": matches(conn, company, q["text"] or ""), "mine": len(mine),
            "todo": todo, "all": conn.execute(
                "SELECT COUNT(*) FROM success_stories").fetchone()[0], "kind": kind_of(q["text"] or "")}
