"""회사 분석(SWOT). 회사마다 하나, 공고 여러 개가 같이 쓴다.

「최신화」: 앱이 뉴스·DART 공시·재무를 먼저 읽고(sources.gather) → AI 1번(공급자 기본 모델)으로 S·W·O·T 를
키워드와 한 문장, 근거 번호로 받아 → 앱이 마크다운으로 그린다. 동생은 MD 에디터에서 고칠 수 있다.
최신화하거나 고치면 앞 글은 `company_swot_history` 에 남는다. 개인 정보는 보내지 않는다(회사·공고 직무 이름만).
"""

from __future__ import annotations

import json
import re
import sqlite3
from datetime import datetime
from pathlib import Path
from urllib.parse import quote

from app.services.company import sources
from app.services.llm import client

VERSION = "swot-1"
KINDS = (("S", "강점"), ("W", "약점"), ("O", "기회"), ("T", "위협"))

PROMPT = """취업 준비생이 「{company}」에 지원하려고 해요. 아래 최신 자료로 이 회사의 SWOT 을 정리해 주세요.
지원하는 공고·직무: {roles}

지킬 것
- 아래 자료(뉴스 N번, 공시 D번, 재무 F)에 있는 사실을 먼저 써요. 각 항목에 근거 번호를 달아요(예: ["N3", "F"]).
- 자료에 없는 업계 일반 지식은 꼭 필요할 때만, 근거를 ["일반"]으로 달아요. 숫자·날짜는 자료에 있는 것만.
- point 는 15자 안 키워드, detail 은 50자 안 한 문장. 항목마다 2~4개.
- for_essay: 이 회사 자소서·면접에서 지원자가 연결해 쓸 만한 회사 쪽 포인트(최근 사업·전략) 2~4개.
- check: 자료만으로는 알 수 없어 면접 전에 직접 확인하면 좋은 것 1~3개.
- 오래된 기사보다 최근 기사를 더 무겁게 봐요. 오늘은 {today}.

JSON 하나로만 답해 주세요:
{{"one_line": "회사 한 줄 요약(40자 안)",
  "S": [{{"point": "", "detail": "", "src": ["N1"]}}], "W": [], "O": [], "T": [],
  "for_essay": [{{"point": "", "detail": "", "src": []}}], "check": [""]}}

자료
{material}
"""


WEB_VERSION = "swot-web-1"
WEB_PROMPT = """
심층 웹 서치
- 위 자료만 보지 말고 웹을 직접 여러 번 찾아 읽어요: 회사 IR·사업보고서 요약, 최근 6개월 기사, 증권사·신용평가 리포트 요약, 사업 부문별 실적·전략, 경쟁사 비교, 채용·조직 문화.
- 웹에서 찾은 사실은 근거를 W번호로 달고(예: ["W2"]), 읽은 글을 web 목록에 W1부터 차례로 적어요(제목·주소·날짜). 주소는 실제로 연 글의 주소만.
- 찾지 못한 건 지어내지 말고 check 에 남겨요. 같은 내용이면 공식 자료(회사·공시)를 먼저.
- 항목마다 3~5개, detail 은 80자 안 한 문장까지 써도 돼요.

답 JSON 에 이 칸을 더해 주세요:
"web": [{{"n": "W1", "title": "", "url": "https://...", "date": "YYYY-MM-DD"}}]
"""


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def links(company: str) -> list[dict]:
    """SWOT 할 때 늘 보는 곳 바로 가기(새 탭). 검색 주소가 바뀌어도 사이트 첫 화면은 열린다."""
    q = quote(company)
    return [
        {"label": "DART 공시", "url": f"https://dart.fss.or.kr/dsab007/main.do?option=corp&textCrpNm={q}", "tip": "사업보고서의 「사업의 내용」·「이사의 경영진단」이 SWOT 재료예요"},
        {"label": "뉴스", "url": f"https://search.naver.com/search.naver?where=news&query={q}&sort=1", "tip": "네이버 뉴스 최신순"},
        {"label": "주가·재무", "url": f"https://search.naver.com/search.naver?query={q}+%EC%A3%BC%EA%B0%80", "tip": "상장사면 네이버 증권으로 이어져요"},
        {"label": "증권사 리포트", "url": f"https://consensus.hankyung.com/analysis/list?search_text={q}", "tip": "한경 컨센서스: 증권사 애널리스트 리포트"},
        {"label": "기업 리뷰", "url": f"https://www.jobplanet.co.kr/search?query={q}", "tip": "잡플래닛: 현직자 리뷰·면접 후기"},
        {"label": "채용·기업정보", "url": f"https://www.saramin.co.kr/zf_user/search/company?searchword={q}", "tip": "사람인 기업정보: 업력·사원수·연봉 정보"},
        {"label": "독금사 카페", "url": "https://cafe.naver.com/dokkm", "tip": "취업 카페: 회사 이름으로 합격 수기·면접 후기를 찾아보세요(연 글은 확장 「합격 수기」로 저장)"},
        {"label": "공공기관이면", "url": "https://www.alio.go.kr/", "tip": "알리오: 공공기관 경영 공시"},
    ]


# ---------------------------------------------------------------- 같은 회사 가르기
# 이름으로 가른다(sources.norm: (주)·주식회사·띄어쓰기 무시). 이름을 다르게 쓴 같은 회사(NH투자증권·엔에이치투자증권)는
# 동생이 「같은 회사로 합치기」로 묶고, 그 이름은 설정 company.alias(이름 → 대표 이름)에 남아 다음 공고에도 쓴다.
ALIAS = "company.alias"


def aliases(conn) -> dict[str, str]:
    from app.db.settings import get_setting
    return get_setting(conn, ALIAS) or {}


def key(conn, company: str) -> str:
    n = sources.norm(company)
    return aliases(conn).get(n, n)


def names_of(conn, sid: int) -> list[str]:
    """이 회사로 합친 다른 이름들."""
    n = get(conn, sid)["norm"]
    out = {}
    for r in conn.execute("SELECT company FROM postings WHERE company != ''"):
        if sources.norm(r["company"]) != n and key(conn, r["company"]) == n:
            out[sources.norm(r["company"])] = r["company"]
    for a, t in aliases(conn).items():
        if t == n and a not in out:
            out[a] = a
    return [{"norm": k, "name": v} for k, v in out.items()]


def merge(conn, sid: int, other: str) -> None:
    """다른 이름(other)을 이 회사로. 그 이름으로 만든 분석이 있으면 이 회사 기록에 옮기고 지운다."""
    from app.db.settings import set_setting
    target = get(conn, sid)["norm"]
    o = key(conn, other)
    if not o or o == target:
        return
    al = aliases(conn)
    for a, t in list(al.items()):   # 그 이름에 묶였던 이름들도 같이
        if t == o:
            al[a] = target
    al[o] = target
    al.pop(target, None)
    set_setting(conn, ALIAS, al)
    row = conn.execute("SELECT id, md, report_md FROM company_swot WHERE norm = ?", (o,)).fetchone()
    if row:
        conn.execute("UPDATE company_swot_history SET swot_id = ? WHERE swot_id = ?", (sid, row["id"]))
        _keep(conn, sid, row["md"] or "", "ai")
        _keep(conn, sid, row["report_md"] or "", "report")
        conn.execute("DELETE FROM company_swot WHERE id = ?", (row["id"],))
    conn.commit()


def split(conn, other_norm: str) -> None:
    """합친 이름을 다시 다른 회사로."""
    from app.db.settings import set_setting
    al = aliases(conn)
    al.pop(other_norm, None)
    set_setting(conn, ALIAS, al)
    conn.commit()


# ---------------------------------------------------------------- 저장

def get_or_create(conn: sqlite3.Connection, company: str) -> int:
    company = (company or "").strip()
    if not company:
        raise ValueError("회사 이름이 없어요.")
    n = key(conn, company)
    row = conn.execute("SELECT id FROM company_swot WHERE norm = ?", (n,)).fetchone()
    if row:
        return row[0]
    sid = conn.execute("INSERT INTO company_swot(company, norm) VALUES (?, ?)", (company, n)).lastrowid
    conn.commit()
    return sid


def find(conn: sqlite3.Connection, company: str) -> dict | None:
    row = conn.execute("SELECT * FROM company_swot WHERE norm = ?", (key(conn, company),)).fetchone()
    return _row(row) if row else None


def _row(row) -> dict:
    d = dict(row)
    d["data"] = json.loads(d["data_json"]) if d.get("data_json") else None
    d["sources"] = json.loads(d["sources_json"]) if d.get("sources_json") else None
    return d


def get(conn: sqlite3.Connection, sid: int) -> dict:
    row = conn.execute("SELECT * FROM company_swot WHERE id = ?", (sid,)).fetchone()
    if row is None:
        raise KeyError(sid)
    return _row(row)


def _keep(conn, sid: int, md: str, kind: str) -> None:
    if md.strip():
        conn.execute("INSERT INTO company_swot_history(swot_id, md, kind) VALUES (?, ?, ?)", (sid, md, kind))


def save_md(conn: sqlite3.Connection, sid: int, md: str) -> bool:
    """동생이 고친 글. 같으면 안 늘린다."""
    cur = get(conn, sid)
    md = md.replace("\r\n", "\n").strip()
    if md == (cur["md"] or "").strip():
        return False
    _keep(conn, sid, cur["md"], "edit" if cur["edited_at"] else "ai")
    conn.execute("UPDATE company_swot SET md = ?, edited_at = ? WHERE id = ?", (md, _now(), sid))
    conn.commit()
    return True


def history(conn: sqlite3.Connection, sid: int, part: str = "swot") -> list[dict]:
    """part: swot(kind ai·edit) 또는 report(기업 분석, kind report·report-edit)."""
    op = "LIKE" if part == "report" else "NOT LIKE"
    return [dict(r) for r in conn.execute(
        f"SELECT id, kind, created_at, length(md) AS n FROM company_swot_history WHERE swot_id = ? AND kind {op} 'report%' ORDER BY id DESC", (sid,))]


def restore(conn: sqlite3.Connection, sid: int, hid: int) -> str:
    """그 버전으로 되돌린다. 돌려주는 값은 되돌린 쪽(swot·report)."""
    row = conn.execute("SELECT md, kind FROM company_swot_history WHERE id = ? AND swot_id = ?", (hid, sid)).fetchone()
    if row is None:
        raise KeyError(hid)
    if row["kind"].startswith("report"):
        from app.services.company import report
        report.save_md(conn, sid, row["md"])
        return "report"
    save_md(conn, sid, row["md"])
    return "swot"


def all_companies(conn: sqlite3.Connection) -> list[dict]:
    """공고에 나온 회사 + 분석을 만든 회사. 이름이 같은 회사는 하나로."""
    out: dict[str, dict] = {}
    al = aliases(conn)
    for r in conn.execute("SELECT id, company, title, status, deadline_at FROM postings WHERE company != '' ORDER BY id DESC"):
        n = sources.norm(r["company"])
        n = al.get(n, n)
        c = out.setdefault(n, {"company": r["company"], "postings": [], "swot": None})
        c["postings"].append(dict(r))
    for r in conn.execute("SELECT * FROM company_swot"):
        c = out.setdefault(r["norm"], {"company": r["company"], "postings": [], "swot": None})
        c["swot"] = _row(r)
    return sorted(out.values(), key=lambda c: (c["swot"] is None or not c["swot"]["md"], c["company"]))


# ---------------------------------------------------------------- 최신화(AI 1번)

def _material(src: dict) -> str:
    lines = []
    for i, n in enumerate(src.get("news") or [], 1):
        lines.append(f"N{i}. {n['date']} {n['title']} ({n['source']})")
    d = src.get("dart") or {}
    for i, f in enumerate(d.get("filings") or [], 1):
        lines.append(f"D{i}. {f['date']} 공시: {f['title']}")
    fin = d.get("fin")
    if fin:
        lines.append(f"F. {fin['year']}년 사업보고서 주요 계정(원, 당기 / 전기 / 전전기)")
        for a in fin["accounts"]:
            lines.append(f"   {a['account']}: {a['now']} / {a['prev']} / {a['prev2']}")
    return "\n".join(lines) or "(읽은 자료가 없어요. 일반 지식으로만, 근거는 [\"일반\"])"


def _roles(conn, company: str) -> str:
    n = key(conn, company)
    rows = [r for r in conn.execute("SELECT company, title, job_family, role FROM postings") if key(conn, r["company"]) == n]
    names = [" · ".join(x for x in (r["title"], r["job_family"], r["role"]) if x) for r in rows]
    return ", ".join(dict.fromkeys(x for x in names if x))[:300] or "(아직 없음)"


def _items(data: dict, k: str) -> list[dict]:
    out = []
    for x in (data.get(k) or [])[:6]:
        if isinstance(x, dict) and str(x.get("point") or "").strip():
            out.append({"point": str(x["point"]).strip()[:30], "detail": str(x.get("detail") or "").strip()[:120],
                        "src": [str(s) for s in (x.get("src") or []) if s][:4]})
    return out


def render(company: str, data: dict, src: dict) -> str:
    """AI 답(키워드·한 문장·근거) → 마크다운. 근거 번호는 출처 목록의 링크로."""
    news, d = src.get("news") or [], src.get("dart") or {}
    filings = d.get("filings") or []
    web = {w["n"]: w for w in web_sources(data)}

    def cite(ids: list[str]) -> str:
        out = []
        for s in ids:
            s = s.strip().upper()
            if s.startswith("N") and s[1:].isdigit() and 0 < int(s[1:]) <= len(news):
                out.append(f"[{s}]({news[int(s[1:]) - 1]['url']})" if news[int(s[1:]) - 1]["url"] else s)
            elif s.startswith("D") and s[1:].isdigit() and 0 < int(s[1:]) <= len(filings):
                out.append(f"[{s}]({filings[int(s[1:]) - 1]['url']})")
            elif s.startswith("W") and s in web:
                out.append(f"[{s}]({web[s]['url']})")
            elif s == "F" and d.get("fin"):
                out.append("재무")
            elif s in ("일반", "GENERAL"):
                out.append("일반")
        return f" · {' '.join(out)}" if out else ""

    day = (src.get("at") or _now())[:10]
    parts = [f"# {company} SWOT", "", f"> {data.get('one_line') or ''}".rstrip(), "",
             f"*{'심층 웹 서치' if web else '최신화'} {day} · 뉴스 {len(news)}건 · 공시 {len(filings)}건" + (f" · {d['fin']['year']}년 재무" if d.get("fin") else "")
             + (f" · 웹 자료 {len(web)}건" if web else "") + "*", ""]
    for k, name in KINDS:
        parts.append(f"## {k} {name}")
        items = _items(data, k)
        parts += [f"- **{x['point']}** — {x['detail']}{cite(x['src'])}" for x in items] or ["- (자료에서 찾지 못했어요)"]
        parts.append("")
    if fe := _items(data, "for_essay"):
        parts.append("## 자소서·면접에 쓸 포인트")
        parts += [f"- **{x['point']}** — {x['detail']}{cite(x['src'])}" for x in fe]
        parts.append("")
    checks = [str(c).strip() for c in (data.get("check") or []) if str(c).strip()][:3]
    if checks:
        parts.append("## 더 확인할 것")
        parts += [f"- {c[:80]}" for c in checks]
        parts.append("")
    if web:
        parts.append("## 웹에서 읽은 자료")
        parts += [f"- {w['n']} [{w['title']}]({w['url']})" + (f" · {w['date']}" if w["date"] else "") for w in web.values()]
        parts.append("")
    if src.get("notes"):
        parts += ["## 못 읽은 자료", *[f"- {n}" for n in src["notes"]], ""]
    return "\n".join(parts).strip() + "\n"


def refresh(conn: sqlite3.Connection, data_dir: Path, sid: int, provider=None, web: bool = False) -> str:
    """최신 자료를 읽고 AI 1번으로 다시 만든다. 앞 글은 기록에 남긴다. 돌려주는 글은 끝났을 때 알림."""
    cur = get(conn, sid)
    company = cur["company"]
    src = sources.gather(conn, data_dir, company)
    prompt = PROMPT.format(company=company, roles=_roles(conn, company), today=datetime.now().strftime("%Y-%m-%d"),
                           material=_material(src)) + (WEB_PROMPT if web else "")
    provider = provider or client.pick_provider(conn, "swot")
    data = client.complete_json(conn, provider, "swot", WEB_VERSION if web else VERSION, prompt)
    if not isinstance(data, dict) or not any(_items(data, k) for k, _ in KINDS):
        raise client.LLMError("AI 답에 SWOT 이 없어요. 잠시 뒤 다시 해 주세요.")
    md = render(company, data, src)
    _keep(conn, sid, cur["md"] or "", "edit" if cur["edited_at"] else "ai")
    conn.execute("UPDATE company_swot SET md = ?, data_json = ?, sources_json = ?, ai_at = ?, edited_at = NULL WHERE id = ?",
                 (md, json.dumps(data, ensure_ascii=False), json.dumps(src, ensure_ascii=False), _now(), sid))
    conn.commit()
    got = f"뉴스 {len(src['news'])}건" + (f"·공시 {len((src['dart'] or {}).get('filings') or [])}건" if src.get("dart") else "")
    if web:
        got += f"·웹 자료 {len(web_sources(data))}건"
        return f"{company} 분석을 심층 웹 서치({got})로 새로 만들었어요."
    return f"{company} 분석을 최신 자료({got})로 새로 만들었어요." + (" " + src["notes"][0] if src["notes"] else "")


def web_sources(data: dict) -> list[dict]:
    """심층 웹 서치 답의 web 목록. 주소가 http(s) 인 것만, W번호는 답에 적힌 대로(없으면 차례로)."""
    out, seen = [], set()
    for i, w in enumerate((data or {}).get("web") or [], 1):
        if not isinstance(w, dict):
            continue
        url = str(w.get("url") or "").strip()
        if not re.match(r"^https?://\S+$", url):
            continue
        n = str(w.get("n") or f"W{i}").strip().upper()
        if not re.fullmatch(r"W\d+", n) or n in seen:
            continue
        seen.add(n)
        title = re.sub(r"[\[\]\n]", " ", str(w.get("title") or "").strip())[:80] or url[:60]
        out.append({"n": n, "title": title, "url": url.replace(")", "%29"), "date": str(w.get("date") or "").strip()[:10]})
    return out[:30]


def deep(conn: sqlite3.Connection, data_dir: Path, sid: int, provider=None) -> str:
    """「심층 웹 서치」: 앱이 읽은 뉴스·공시에 더해, 웹 검색을 켠 AI 가 직접 기사·IR 을 여러 번 찾아 읽고 정리한다.
    AI 1번이지만 몇 분 걸리고 사용량을 더 쓴다. 보내는 건 회사·공고 직무 이름뿐."""
    return refresh(conn, data_dir, sid, provider or client.web_provider(conn), web=True)


def chips(sw: dict | None) -> dict | None:
    """공고 화면용: S·W·O·T 키워드만."""
    if not sw or not sw.get("data"):
        return None
    d = sw["data"]
    return {"one_line": d.get("one_line") or "", "kinds": [(k, name, [x["point"] for x in _items(d, k)][:3]) for k, name in KINDS],
            "at": sw.get("ai_at")}



ESSAY_CHARS = 3500   # 자소서 프롬프트에 넣는 회사 분석 글 길이
ASK_RE = re.compile(r"지원\S{0,3}\s*(동기|이유)|왜\s*(우리|당사)|입사\s*(후|하면)|포부|비전|당사|우리\s*회사|회사를|기업을|산업|업계|시장|선택한\s*이유|관심을\s*갖게")


def wanted(question: dict) -> bool:
    """문항마다 회사 분석을 넣을지. 동생이 정했으면 그대로, 아니면 지원 동기·포부·회사를 묻는 문항만."""
    v = question["use_swot"] if "use_swot" in question.keys() else None
    if v is not None:
        return bool(v)
    return bool(ASK_RE.search(question["text"] or ""))


def _plain_md(md: str) -> str:
    """링크 주소는 빼고 근거 번호만 남긴다(전송량)."""
    md = re.sub(r"\[([^\]]+)\]\((https?://[^)]+)\)", r"\1", md or "")
    return re.sub(r"\n{3,}", "\n\n", md).strip()


def essay_lines(conn: sqlite3.Connection, company: str | None, question=None, limit: int = ESSAY_CHARS) -> list[str]:
    """그 문항이 회사 분석을 켰으면 회사 분석 글 전체(동생이 고친 글 그대로, 링크 주소만 뺌)와 쓰는 법. 아니면 [].
    AI 호출 없음."""
    if not company or (question is not None and not wanted(question)):
        return []
    try:
        sw = find(conn, company)
    except sqlite3.Error:
        return []
    md = _plain_md((sw or {}).get("md") or "")
    if not md:
        return []
    if len(md) > limit:
        md = md[:limit].rsplit("\n", 1)[0] + "\n(이하 생략)"
    return ["", "회사 분석 (C, 지원자가 이 문항에 꼭 참고하라고 켠 자료):",
            "- 지원 동기·포부·회사 이해는 아래 분석의 구체적인 사업·전략·최근 소식을 근거로 쓴다(근거는 src 에 \"C\"). "
            "「업계 선두」「성장하는 회사」 같은 누구나 쓰는 말 대신 분석에 나온 이름·숫자·사업을 짚는다.",
            "- 강점·기회는 내 경험이 기여할 곳과 잇고, 약점·위협은 회사를 깎지 말고 내가 보탤 수 있는 곳으로만 쓴다.",
            "- 분석에 없는 회사 사실은 지어내지 않는다.", "<<<", md, ">>>"]
