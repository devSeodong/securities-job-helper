"""회사 「기업 분석」. SWOT 과 따로, 증권사 리포트처럼 사업 구조·실적·업계 위치·성장 포인트·리스크·최근 딜·
면접 예상 질문을 정리한다. 회사마다 하나(`company_swot.report_*`), 앞 글은 `company_swot_history`(kind report·report-edit).

자료: SWOT 과 같은 뉴스·공시·재무(`sources.gather`) + 자본시장 전문 매체(더벨·딜사이트·IB토마토) 기사 제목(구글 뉴스 site: 검색).
재무 지표(매출 성장·영업이익률·부채비율·ROE)는 앱이 계산해 AI 에 주고 글에도 그대로 그린다(AI 가 숫자를 만들지 않게).
금융사(증권·자산운용·은행 …)는 수익 구조·리그테이블 같은 금융업 관점을 더 묻는다. 투자 의견·목표 주가는 내지 않는다.
보내는 건 회사·공고 직무 이름과 공개 자료 제목·숫자뿐.
"""

from __future__ import annotations

import json
import re
import sqlite3
from datetime import datetime
from pathlib import Path
from urllib.parse import quote

from app.services.company import fin as finmod, sources, swot
from app.services.llm import client

VERSION = "report-2"
WEB_VERSION = "report-web-2"
DEAL_DAYS = 365
FIN_RE = re.compile(r"증권|투자|자산운용|운용|캐피탈|금융|은행|보험|카드|저축|신탁|선물|저축은행")

SECTIONS = (   # (답 칸, 제목)
    ("position", "업계 위치·경쟁"),
    ("results", "실적 읽기"),
    ("drivers", "성장 포인트"),
    ("risks", "리스크"),
    ("deals", "최근 딜·자본시장 소식"),
)

PROMPT = """취업 준비생이 「{company}」에 지원하려고 해요. 증권사 애널리스트의 기업 분석 리포트처럼 이 회사를 정리해 주세요.
지원하는 공고·직무: {roles}

지킬 것
- 아래 자료(뉴스 N번, 자본시장 매체 기사 B번, 공시 D번, 재무 F·지표 K)에 있는 사실을 먼저 써요. 항목마다 근거 번호를 달아요(예: ["N3", "K"]).
- 자료에 없는 업계 일반 지식은 꼭 필요할 때만, 근거 ["일반"]. 숫자·날짜는 자료에 있는 것만 써요. 재무 숫자는 지표 K 를 그대로 인용해요.
- 투자 의견(매수·매도)이나 목표 주가는 내지 마요. 지원자가 회사를 이해하고 면접에서 말하기 위한 분석이에요.
- point 는 15자 안 키워드, detail 은 60자 안 한 문장. 항목마다 2~4개.
- business: 사업 부문(이름, 무엇으로 돈을 버는지 한 문장, 비중을 알면 share 에 「매출 40%」처럼, 모르면 빈 칸).
- peers: 비교할 경쟁사 이름 2~5개.
- interview: 이 회사·직무 면접에서 나올 만한 회사·업계 질문 3~5개와 답할 때 짚을 포인트(point, 50자 안).
- check: 자료만으로는 알 수 없어 직접 확인하면 좋은 것 1~3개.
- news_sum: 뉴스 N번·자본시장 기사 B번 중 이 회사에 중요한 것 많아야 12개를, 지원자가 알아야 할 점 한 줄(40자 안)로.
{fin_rule}- 오래된 기사보다 최근 기사를 더 무겁게 봐요. 오늘은 {today}.

JSON 하나로만 답해 주세요:
{{"one_line": "이 회사를 한 줄로(40자 안)",
  "business": [{{"name": "", "detail": "", "share": "", "src": []}}],
  "peers": [""],
  "position": [{{"point": "", "detail": "", "src": []}}], "results": [], "drivers": [], "risks": [], "deals": [],{fin_key}
  "interview": [{{"q": "", "point": ""}}], "check": [""],
  "news_sum": [{{"src": "N1", "say": ""}}]}}

자료
{material}
"""

FIN_RULE = """- 금융회사라서 금융업 관점(finance_view)도 2~4개: 수익 구조(위탁매매·IB·WM·자산관리·트레이딩·이자 같은 부문 비중), \
IB 리그테이블(ECM·DCM·M&A 순위), 자본 규모·건전성, 부동산 PF·충당금 같은 업계 이슈 중 자료에 있는 것.
"""

WEB_PROMPT = """
심층 웹 서치
- 위 자료만 보지 말고 웹을 직접 여러 번 찾아 읽어요: 회사 IR 자료·사업보고서 요약, 증권사 기업 분석 리포트 요약(네이버 증권 리서치·한경 컨센서스),
  더벨·딜사이트·IB토마토 같은 자본시장 매체 기사, 업계 순위·점유율, 경쟁사 비교.
- 웹에서 찾은 사실은 근거를 W번호로 달고(예: ["W2"]), 읽은 글을 web 목록에 W1부터 차례로 적어요(제목·주소·날짜). 주소는 실제로 연 글의 주소만.
- 찾지 못한 건 지어내지 말고 check 에 남겨요. 항목마다 3~5개, detail 은 80자 안까지 써도 돼요.

답 JSON 에 이 칸을 더해 주세요:
"web": [{{"n": "W1", "title": "", "url": "https://...", "date": "YYYY-MM-DD"}}]
"""


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def is_financial(company: str, roles: str = "") -> bool:
    return bool(FIN_RE.search(company or ""))


def links(company: str) -> list[dict]:
    """기업 분석할 때 보는 곳(새 탭). 검색 주소를 모르는 곳은 첫 화면."""
    q = quote(company)
    return [
        {"label": "증권사 리포트(네이버)", "url": "https://finance.naver.com/research/company_list.naver", "tip": "네이버 증권 리서치: 종목·산업 분석 리포트. 회사 이름으로 찾아보세요"},
        {"label": "증권사 리포트(한경)", "url": f"https://consensus.hankyung.com/analysis/list?search_text={q}", "tip": "한경 컨센서스: 애널리스트 리포트"},
        {"label": "데일리 시황", "url": "https://finance.naver.com/research/market_info_list.naver", "tip": "네이버 증권 리서치: 증권사 데일리 시황"},
        {"label": "더벨", "url": "https://www.thebell.co.kr/front/index.asp", "tip": "자본시장·IB 전문 매체(일부 기사는 유료)"},
        {"label": "딜사이트", "url": f"https://dealsite.co.kr/search?LIKE={q}", "tip": "딜사이트에서 이 회사 기사 검색"},
        {"label": "IB토마토", "url": "https://www.ibtomato.com/", "tip": "자본시장 전문 매체: 딜·IPO·리그테이블"},
        {"label": "DART 공시", "url": f"https://dart.fss.or.kr/dsab007/main.do?option=corp&textCrpNm={q}", "tip": "사업보고서 「사업의 내용」에 부문별 매출이 있어요"},
        {"label": "주가·재무", "url": f"https://search.naver.com/search.naver?query={q}+%EC%A3%BC%EA%B0%80", "tip": "상장사면 네이버 증권으로 이어져요"},
    ]


# ---------------------------------------------------------------- 만들기

def gather(conn, data_dir: Path, company: str) -> dict:
    src = sources.gather(conn, data_dir, company)
    try:
        src["deals"] = sources.news(company, DEAL_DAYS, sources.DEAL_SITES)
    except sources.SourceError as e:
        src["deals"] = []
        src["notes"].append(f"자본시장 매체 기사: {e}")
    src["fin"] = finmod.collect(conn, data_dir, company)
    src["notes"] += [n for n in src["fin"]["notes"] if n not in src["notes"]]
    return src


def _material(src: dict) -> str:
    lines = [swot._material(src)] if (src.get("news") or src.get("dart")) else []
    for i, n in enumerate(src.get("deals") or [], 1):
        lines.append(f"B{i}. {n['date']} {n['title']} ({n['source']})")
    if k := finmod.lines(src.get("fin")):
        lines.append("K. 앱이 DART·주가로 계산한 숫자")
        lines += [f"   {x}" for x in k]
    return "\n".join(lines) or "(읽은 자료가 없어요. 일반 지식으로만, 근거는 [\"일반\"])"


def _items(data: dict, k: str) -> list[dict]:
    return swot._items(data, k)


def render(company: str, data: dict, src: dict) -> str:
    news, deals, d = src.get("news") or [], src.get("deals") or [], src.get("dart") or {}
    filings = d.get("filings") or []
    web = {w["n"]: w for w in swot.web_sources(data)}
    fin = d.get("fin")

    def cite(ids: list[str]) -> str:
        out = []
        for s in ids:
            s = str(s).strip().upper()
            n = int(s[1:]) if s[1:].isdigit() else 0
            if s[:1] == "N" and 0 < n <= len(news):
                out.append(f"[{s}]({news[n - 1]['url']})" if news[n - 1]["url"] else s)
            elif s[:1] == "B" and 0 < n <= len(deals):
                out.append(f"[{s}]({deals[n - 1]['url']})" if deals[n - 1]["url"] else s)
            elif s[:1] == "D" and 0 < n <= len(filings):
                out.append(f"[{s}]({filings[n - 1]['url']})")
            elif s[:1] == "W" and s in web:
                out.append(f"[{s}]({web[s]['url']})")
            elif s in ("F", "K") and (fin or (src.get("fin") or {}).get("annual")):
                out.append("재무")
            elif s in ("일반", "GENERAL"):
                out.append("일반")
        return f" · {' '.join(dict.fromkeys(out))}" if out else ""

    def bullets(k: str) -> list[str]:
        return [f"- **{x['point']}** — {x['detail']}{cite(x['src'])}" for x in _items(data, k)]

    day = (src.get("at") or _now())[:10]
    parts = [f"# {company} 기업 분석", "", f"> {data.get('one_line') or ''}".rstrip(), "",
             f"*{'심층 웹 서치' if web else '분석'} {day} · 뉴스 {len(news)}건 · 자본시장 기사 {len(deals)}건 · 공시 {len(filings)}건"
             + (f" · {fin['year']}년 재무" if fin else "") + (f" · 웹 자료 {len(web)}건" if web else "") + "*", ""]
    if k := finmod.lines(src.get("fin")):
        parts += ["## 숫자로 보기", *[f"- {x}" for x in k], ""]
    biz = []
    for x in (data.get("business") or [])[:6]:
        if isinstance(x, dict) and str(x.get("name") or "").strip():
            share = str(x.get("share") or "").strip()[:20]
            biz.append(f"- **{str(x['name']).strip()[:30]}**" + (f" ({share})" if share else "")
                       + f" — {str(x.get('detail') or '').strip()[:120]}{cite([str(s) for s in x.get('src') or []][:4])}")
    if biz:
        parts += ["## 사업 구조", *biz, ""]
    if fv := bullets("finance_view"):
        parts += ["## 금융업 관점", *fv, ""]
    for k, name in SECTIONS:
        if b := bullets(k):
            parts += [f"## {name}", *b, ""]
    peers = [str(p).strip()[:20] for p in data.get("peers") or [] if str(p).strip()][:5]
    if peers:
        parts += ["## 비교할 회사", "- " + " · ".join(peers), ""]
    qa = [x for x in (data.get("interview") or [])[:5] if isinstance(x, dict) and str(x.get("q") or "").strip()]
    if qa:
        parts.append("## 면접에서 나올 질문")
        parts += [f"- **{str(x['q']).strip()[:80]}** — {str(x.get('point') or '').strip()[:100]}" for x in qa]
        parts.append("")
    checks = [str(c).strip() for c in (data.get("check") or []) if str(c).strip()][:3]
    if checks:
        parts += ["## 더 확인할 것", *[f"- {c[:80]}" for c in checks], ""]
    if web:
        parts.append("## 웹에서 읽은 자료")
        parts += [f"- {w['n']} [{w['title']}]({w['url']})" + (f" · {w['date']}" if w["date"] else "") for w in web.values()]
        parts.append("")
    if src.get("notes"):
        parts += ["## 못 읽은 자료", *[f"- {n}" for n in src["notes"]], ""]
    return "\n".join(parts).strip() + "\n"


def make(conn: sqlite3.Connection, data_dir: Path, sid: int, provider=None, web: bool = False) -> str:
    cur = swot.get(conn, sid)
    company = cur["company"]
    src = gather(conn, data_dir, company)
    roles = swot._roles(conn, company)
    fin = is_financial(company, roles)
    prompt = PROMPT.format(company=company, roles=roles, today=datetime.now().strftime("%Y-%m-%d"), material=_material(src),
                           fin_rule=FIN_RULE if fin else "",
                           fin_key='\n  "finance_view": [{{"point": "", "detail": "", "src": []}}],'.replace("{{", "{").replace("}}", "}") if fin else "") \
        + (WEB_PROMPT.replace("{{", "{").replace("}}", "}") if web else "")
    # 숫자는 AI 가 실패해도 화면에 보이게 먼저 남긴다
    conn.execute("UPDATE company_swot SET report_sources_json = ? WHERE id = ?", (json.dumps(src, ensure_ascii=False), sid))
    conn.commit()
    provider = provider or (client.web_provider(conn) if web else client.pick_provider(conn, "swot"))
    data = client.complete_json(conn, provider, "swot", WEB_VERSION if web else VERSION, prompt)
    if not isinstance(data, dict) or not any(_items(data, k) for k, _ in SECTIONS):
        raise client.LLMError("AI 답에 기업 분석이 없어요. 잠시 뒤 다시 해 주세요.")
    finmod.add_peers(conn, data_dir, src["fin"], [str(p) for p in data.get("peers") or [] if str(p).strip()])
    md = render(company, data, src)
    swot._keep(conn, sid, cur.get("report_md") or "", "report-edit" if cur.get("report_edited_at") else "report")
    conn.execute("UPDATE company_swot SET report_md = ?, report_json = ?, report_sources_json = ?, report_at = ?, report_edited_at = NULL WHERE id = ?",
                 (md, json.dumps(data, ensure_ascii=False), json.dumps(src, ensure_ascii=False), _now(), sid))
    conn.commit()
    got = f"뉴스 {len(src['news'])}건·자본시장 기사 {len(src['deals'])}건" + (f"·공시 {len((src['dart'] or {}).get('filings') or [])}건" if src.get("dart") else "")
    if web:
        return f"{company} 기업 분석을 심층 웹 서치({got}·웹 자료 {len(swot.web_sources(data))}건)로 만들었어요."
    return f"{company} 기업 분석을 만들었어요({got})." + (" " + src["notes"][0] if src["notes"] else "")


def save_md(conn: sqlite3.Connection, sid: int, md: str) -> bool:
    cur = swot.get(conn, sid)
    md = md.replace("\r\n", "\n").strip()
    if md == (cur.get("report_md") or "").strip():
        return False
    swot._keep(conn, sid, cur.get("report_md") or "", "report-edit" if cur.get("report_edited_at") else "report")
    conn.execute("UPDATE company_swot SET report_md = ?, report_edited_at = ? WHERE id = ?", (md, _now(), sid))
    conn.commit()
    return True


def view_sources(sw: dict) -> dict | None:
    return json.loads(sw["report_sources_json"]) if sw.get("report_sources_json") else None


# ---------------------------------------------------------------- 화면(기업 분석 탭)

GROUPS = (("drivers", "성장 포인트"), ("risks", "리스크"), ("deals", "최근 딜·자본시장"), ("position", "업계 위치"),
          ("results", "실적 읽기"), ("finance_view", "금융업 관점"))
DEAL_HOSTS = tuple(sources.DEAL_SITES)


def _news(src: dict, data: dict) -> list[dict]:
    """뉴스 N + 자본시장 기사 B 를 최신부터 하나로. AI 한 줄 요약이 있으면 붙인다."""
    sums = {}
    for x in (data or {}).get("news_sum") or []:
        if isinstance(x, dict) and str(x.get("say") or "").strip():
            sums[str(x.get("src") or "").strip().upper()] = str(x["say"]).strip()[:80]
    seen: dict[str, dict] = {}
    for pre, kind in (("B", "deal"), ("N", "news")):
        for i, n in enumerate(src.get("deals" if pre == "B" else "news") or [], 1):
            key = re.sub(r"\W", "", n["title"])
            say = sums.get(f"{pre}{i}", "")
            if key in seen:   # 같은 기사(경제지·자본시장 둘 다에서 찾음)는 하나로, 요약은 있는 쪽
                seen[key]["say"] = seen[key]["say"] or say
                continue
            seen[key] = {**n, "kind": kind, "say": say}
    return sorted(seen.values(), key=lambda x: x["date"], reverse=True)


def dashboard(sw: dict) -> dict:
    src = view_sources(sw) or {}
    data = json.loads(sw["report_json"]) if sw.get("report_json") else {}
    fin = src.get("fin") or {}
    groups = [(name, _items(data, k)) for k, name in GROUPS]
    biz = [x for x in (data.get("business") or [])[:6] if isinstance(x, dict) and str(x.get("name") or "").strip()]
    return {"fin": fin, "sum": finmod.summary(fin), "news": _news(src, data), "one_line": data.get("one_line") or "",
            "groups": [(n, xs) for n, xs in groups if xs], "biz": biz,
            "interview": [x for x in (data.get("interview") or [])[:5] if isinstance(x, dict) and x.get("q")],
            "notes": src.get("notes") or [], "has_ai": bool(data), "has_fin": bool(fin.get("annual"))}


# ---------------------------------------------------------------- 자소서(문항마다 켜고 끔)

ESSAY_CHARS = 2000


def wanted(question) -> bool:
    """동생이 정했으면 그대로, 아니면 회사 분석(SWOT)과 같은 기준(지원 동기·포부·회사를 묻는 문항)."""
    v = question["use_report"] if "use_report" in question.keys() else None
    if v is not None:
        return bool(v)
    return bool(swot.ASK_RE.search(question["text"] or ""))


def essay_lines(conn: sqlite3.Connection, company: str | None, question=None, limit: int = ESSAY_CHARS) -> list[str]:
    """켠 문항이면 기업 분석의 숫자·한 줄·키워드(근거 R). AI 호출 없음."""
    if not company or (question is not None and not wanted(question)):
        return []
    try:
        sw = swot.find(conn, company)
    except sqlite3.Error:
        return []
    if not sw or not (sw.get("report_md") or sw.get("report_sources_json")):
        return []
    d = dashboard(sw)
    body = []
    if d["one_line"]:
        body.append(f"한 줄: {d['one_line']}")
    body += finmod.lines(d["fin"])
    for x in d["biz"]:
        body.append(f"사업: {x['name']}" + (f"({x['share']})" if x.get("share") else "") + f" — {x.get('detail') or ''}")
    for name, xs in d["groups"]:
        body.append(f"{name}: " + "; ".join(f"{x['point']}({x['detail']})" for x in xs))
    text = "\n".join(body)
    if not text:
        return []
    if len(text) > limit:
        text = text[:limit].rsplit("\n", 1)[0] + "\n(이하 생략)"
    return ["", "기업 분석 (R, 지원자가 이 문항에 참고하라고 켠 자료: 실적 숫자·사업 구조·최근 딜):",
            "- 회사 이해·지원 동기는 아래 숫자와 사업·딜 사실을 근거로 구체적으로 쓴다(근거는 src 에 \"R\"). 숫자는 아래 그대로만.",
            "- 투자 의견처럼 회사를 평가하지 말고, 내 경험이 기여할 사업·과제와 잇는다. 없는 사실은 지어내지 않는다.",
            "<<<", text, ">>>"]
