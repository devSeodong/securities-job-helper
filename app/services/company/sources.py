"""회사 분석(SWOT)에 넘길 최신 자료. AI CLI 는 인터넷을 못 보므로 앱이 먼저 읽는다.

- 뉴스: 구글 뉴스 RSS 검색(키 없음). 제목·언론사·날짜·주소만.
- 공시·재무: 금융감독원 OpenDART(무료 인증키, 설정 `company.dart_key`). 회사 고유번호 목록은 데이터 폴더에
  `dart_corp.json` 으로 30일 둔다. 최근 공시 제목 목록, 최근 사업보고서의 주요 계정(매출·영업이익·순이익 …).
읽기에 실패해도 멈추지 않고 그 자료만 빼고 까닭을 남긴다(상장사가 아니면 DART 재무가 없다).
"""

from __future__ import annotations

import io
import json
import re
import time
import zipfile
from datetime import datetime, timedelta
from email.utils import parsedate_to_datetime
from pathlib import Path
from urllib.parse import quote

import httpx
from lxml import etree

from app.db.settings import get_setting

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"
DART = "https://opendart.fss.or.kr/api"
DART_KEY = "company.dart_key"
DART_PICK = "company.dart_pick"   # 앱이 못 찾은 회사를 동생이 고른 DART 회사 {norm(이름): 고유번호}
NEWS_MAX = 25
FILINGS_MAX = 25
CORP_TTL = 30 * 24 * 3600
ACCOUNTS = ("매출액", "수익(매출액)", "영업수익", "영업이익", "영업이익(손실)", "당기순이익", "당기순이익(손실)",
            "자산총계", "부채총계", "자본총계")


class SourceError(Exception):
    pass


def norm(name: str) -> str:
    """「(주)가나증권」「가나증권 주식회사」「가나 증권」 → 「가나증권」. 같은 회사인지 가를 때."""
    s = re.sub(r"\(\s*(주|유|사|재)\s*\)|㈜|주식\s*회사|유한\s*회사|\b(co\.?,?\s*ltd\.?|inc\.?|corp\.?)\b", "", name or "", flags=re.I)
    return re.sub(r"[\s·.,]+", "", s).lower()


def _get(url: str, params: dict | None = None, timeout: float = 15) -> httpx.Response:
    try:
        r = httpx.get(url, params=params, headers={"User-Agent": UA}, timeout=timeout, follow_redirects=True)
        r.raise_for_status()
        return r
    except httpx.HTTPError as e:
        raise SourceError(f"{url.split('/')[2]} 를 읽지 못했어요") from e


# ---------------------------------------------------------------- 뉴스

DEAL_SITES = ("thebell.co.kr", "dealsite.co.kr", "ibtomato.com")   # 자본시장·IB 전문 매체(기업 분석의 딜 소식)


def news(company: str, days: int = 120, sites: tuple[str, ...] = ()) -> list[dict]:
    """최근 뉴스 제목. 같은 제목은 하나만, 최신부터. sites 를 주면 그 매체 기사만(구글 뉴스 site: 검색)."""
    q = quote(f'"{company}"' + (" (" + " OR ".join(f"site:{x}" for x in sites) + ")" if sites else ""))
    r = _get(f"https://news.google.com/rss/search?q={q}+when:{days}d&hl=ko&gl=KR&ceid=KR:ko")
    try:
        root = etree.fromstring(r.content)
    except etree.XMLSyntaxError as e:
        raise SourceError("뉴스 목록을 읽지 못했어요") from e
    out, seen = [], set()
    for it in root.iter("item"):
        title = (it.findtext("title") or "").strip()
        src = (it.findtext("source") or "").strip()
        if src and title.endswith(" - " + src):
            title = title[: -len(src) - 3].strip()
        key = re.sub(r"\W", "", title)
        if not title or key in seen:
            continue
        seen.add(key)
        try:
            when = parsedate_to_datetime(it.findtext("pubDate") or "").strftime("%Y-%m-%d")
        except (TypeError, ValueError):
            when = ""
        out.append({"title": title[:120], "source": src[:30], "date": when, "url": (it.findtext("link") or "").strip()})
    out.sort(key=lambda x: x["date"], reverse=True)
    return out[:NEWS_MAX]


# ---------------------------------------------------------------- DART

def _corp_list(data_dir: Path, key: str) -> list[dict]:
    path = data_dir / "dart_corp.json"
    if path.exists() and time.time() - path.stat().st_mtime < CORP_TTL:
        try:
            rows = json.loads(path.read_text(encoding="utf-8"))
            if not rows or "eng" in rows[0]:   # 영문 이름이 없던 예전 목록은 다시 받는다
                return rows
        except (OSError, json.JSONDecodeError):
            pass
    r = _get(f"{DART}/corpCode.xml", {"crtfc_key": key}, timeout=60)
    try:
        with zipfile.ZipFile(io.BytesIO(r.content)) as z:
            root = etree.fromstring(z.read(z.namelist()[0]))
    except (zipfile.BadZipFile, IndexError, etree.XMLSyntaxError) as e:
        # 인증키가 틀리면 zip 대신 오류 JSON·XML 이 온다
        raise SourceError("DART 인증키를 확인해 주세요. 회사 목록을 받지 못했어요") from e
    rows = [{"code": x.findtext("corp_code") or "", "name": x.findtext("corp_name") or "", "stock": (x.findtext("stock_code") or "").strip(),
             "eng": (x.findtext("corp_eng_name") or "").strip()} for x in root.iter("list")]
    path.write_text(json.dumps(rows, ensure_ascii=False), encoding="utf-8")
    return rows


def _eng(name: str) -> str:
    """영문 회사 이름 비교용: 「KT&G Corporation」「Dozn Co., Ltd.」 → 「kt&g」「dozn」."""
    s = re.sub(r"\b(co|ltd|inc|corp|corporation|company|limited|holdings?)\b\.?", "", (name or "").lower())
    return re.sub(r"[\s·.,()]+", "", s)


def _names(company: str) -> list[str]:
    """찾아볼 이름들: 그대로, 괄호를 뺀 것, 괄호 안 이름(「더즌(dozn)」 → 더즌·dozn)."""
    out = [company]
    base = re.sub(r"\([^)]*\)", " ", company).strip()
    out += [base] + re.findall(r"\(([^)]*)\)", company)
    return [x for i, x in enumerate(out) if x and x.strip() and x not in out[:i] and not re.fullmatch(r"\s*(주|유|사|재)\s*", x)]


def find_corp(rows: list[dict], company: str) -> dict | None:
    """이름이 같은 회사(공시 한글 이름 → 영문 이름, 괄호 안팎 이름도). 여럿이면 상장사 먼저. 비슷한 이름으로 짐작하지 않는다."""
    for nm in _names(company):
        n, e = norm(nm), _eng(nm)
        hits = [r for r in rows if norm(r["name"]) == n] or ([r for r in rows if r.get("eng") and _eng(r["eng"]) == e] if e else [])
        if hits:
            return sorted(hits, key=lambda r: (not r["stock"], r["name"]))[0]
    return None


def resolve(conn, rows: list[dict], company: str) -> dict | None:
    """동생이 고른 DART 회사가 있으면 그것, 없으면 이름으로 찾는다."""
    try:
        picked = json.loads(get_setting(conn, DART_PICK) or "{}").get(norm(company))
    except (json.JSONDecodeError, AttributeError):
        picked = None
    if picked:
        hit = next((r for r in rows if r["code"] == picked), None)
        if hit:
            return hit
    return find_corp(rows, company)


def pick(conn, company: str, code: str) -> None:
    try:
        d = json.loads(get_setting(conn, DART_PICK) or "{}")
    except json.JSONDecodeError:
        d = {}
    if code:
        d[norm(company)] = code
    else:
        d.pop(norm(company), None)
    from app.db.settings import set_setting
    set_setting(conn, DART_PICK, json.dumps(d, ensure_ascii=False))
    conn.commit()


def candidates(rows: list[dict], query: str, n: int = 8) -> list[dict]:
    """DART 회사 고르기 보기: 한글·영문 이름에 낱말이 들어간 회사, 상장사·짧은 이름 먼저."""
    keys = [k for k in (norm(x) for x in _names(query)) if len(k) >= 2]
    engs = [e for e in (_eng(x) for x in _names(query)) if len(e) >= 2 and e.isascii()]
    hits = [r for r in rows if any(k in norm(r["name"]) or (len(norm(r["name"])) >= 2 and norm(r["name"]) in k) for k in keys)
            or (r.get("eng") and any(e in _eng(r["eng"]) for e in engs))]
    return sorted(hits, key=lambda r: (not r["stock"], len(r["name"]), r["name"]))[:n]


def cached_corps(data_dir: Path) -> list[dict]:
    """화면을 그릴 때는 받지 않고 받아 둔 목록만 본다."""
    try:
        return json.loads((data_dir / "dart_corp.json").read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []


def _amount(s) -> int | None:
    try:
        return int(str(s).replace(",", "").strip())
    except (TypeError, ValueError):
        return None


def dart(conn, data_dir: Path, company: str) -> dict:
    key = (get_setting(conn, DART_KEY) or "").strip()
    if not key:
        raise SourceError("DART 인증키가 없어서 공시·재무는 빼고 봤어요")
    corp = resolve(conn, _corp_list(data_dir, key), company)
    if not corp:
        raise SourceError(f"DART 에서 「{company}」를 찾지 못했어요. 공시 이름이 다를 수 있어요(오른쪽 「DART 회사」에서 골라 주세요)")
    out = {"name": corp["name"], "stock": corp["stock"], "filings": [], "fin": None}
    start = (datetime.now() - timedelta(days=365)).strftime("%Y%m%d")
    d = _get(f"{DART}/list.json", {"crtfc_key": key, "corp_code": corp["code"], "bgn_de": start, "page_count": 100}).json()
    if d.get("status") == "000":
        out["filings"] = [{"date": f"{x['rcept_dt'][:4]}-{x['rcept_dt'][4:6]}-{x['rcept_dt'][6:]}", "title": re.sub(r"\s+", " ", x.get("report_nm", "")).strip(),
                           "url": f"https://dart.fss.or.kr/dsaf001/main.do?rcpNo={x['rcept_no']}"} for x in d.get("list", [])][:FILINGS_MAX]
    elif d.get("status") not in ("013",):   # 013 = 자료 없음
        raise SourceError(f"DART: {d.get('message') or '공시 목록을 받지 못했어요'}")
    year = datetime.now().year
    for y in (year - 1, year - 2):   # 사업보고서(11011)는 다음 해 3월쯤 나온다
        f = _get(f"{DART}/fnlttSinglAcnt.json", {"crtfc_key": key, "corp_code": corp["code"], "bsns_year": y, "reprt_code": "11011"}).json()
        if f.get("status") != "000":
            continue
        rows = f.get("list", [])
        cfs = [r for r in rows if r.get("fs_div") == "CFS"] or rows   # 연결재무제표가 있으면 그것
        acc = []
        for r in cfs:
            if r.get("account_nm") in ACCOUNTS and not any(a["account"] == r["account_nm"] for a in acc):
                acc.append({"account": r["account_nm"], "now": _amount(r.get("thstrm_amount")),
                            "prev": _amount(r.get("frmtrm_amount")), "prev2": _amount(r.get("bfefrmtrm_amount"))})
        if acc:
            out["fin"] = {"year": y, "accounts": acc}
            break
    return out


def gather(conn, data_dir: Path, company: str) -> dict:
    """{"news": [...], "dart": {...} | None, "notes": [못 읽은 까닭]}"""
    out: dict = {"news": [], "dart": None, "notes": [], "at": datetime.now().isoformat(timespec="seconds")}
    try:
        out["news"] = news(company)
    except SourceError as e:
        out["notes"].append(f"뉴스: {e}")
    try:
        out["dart"] = dart(conn, data_dir, company)
    except SourceError as e:
        out["notes"].append(str(e))
    return out
