"""기업 분석 숫자. 모두 공식 API 에서 받고 앱이 계산한다(AI 는 숫자를 만들지 않는다).

- OpenDART(설정 `company.dart_key`, 무료):
  · 단일회사 전체 재무제표(`fnlttSinglAcntAll`): 연간 사업보고서 2번(최근 6년), 분기·반기 보고서(최근 3년) → 매출·영업이익·순이익·
    자산·부채·자본·영업활동현금흐름. 분기 손익은 3개월 값, 4분기는 연간 − 3분기 누적. 연결재무제표가 있으면 그것.
  · 금융회사는 손익계산서의 수수료·이자·금융상품 이익 같은 줄로 「영업수익 구성」을 만든다.
  · 직원 현황(`empSttus`) 3년: 직원 수·평균 근속·1인 평균 급여. 최대주주(`hyslrSttus`), 배당(`alotMatter`).
  · 다중회사 주요계정(`fnlttMultiAcnt`): 비교할 회사의 매출·영업이익·순이익·자본.
- 금융위원회 주식시세정보(공공데이터포털, 설정 `company.price_key`, 무료, 없으면 건너뜀): 3년 종가·시가총액.
받지 못한 자료는 빼고 까닭만 `notes` 에 남긴다. 상장사가 아니면 주가·배당이 없을 수 있다.
"""

from __future__ import annotations

import io
import json
import re
import zipfile
from datetime import date, datetime, timedelta
from pathlib import Path
from urllib.parse import unquote

from app.db.settings import get_setting
from app.services.company import sources
from app.services.company.sources import DART, SourceError, _get

PRICE_KEY = "company.price_key"
# 금융위원회_주식시세정보(공공데이터포털 15094808). 지금 신청한 키는 V2 주소만 받는다. 예전 키를 위해 옛 주소도 한 번 본다
PRICE_API = "https://apis.data.go.kr/1160100/GetStockSecuritiesInfoService_V2/getStockPriceInfo_V2"
PRICE_API_OLD = "https://apis.data.go.kr/1160100/service/GetStockSecuritiesInfoService/getStockPriceInfo"
PRICE_HELP = "공공데이터포털에서 「금융위원회_주식시세정보」를 활용신청했는지, 일반 인증키(Decoding)를 넣었는지 확인해 주세요"

ANNUAL, Q1, H1, Q3 = "11011", "11013", "11012", "11014"

# 계정 열쇠 → (account_id, 이름들). 이름은 띄어쓰기를 빼고 비교한다.
ACC = {
    "sales": (("ifrs-full_Revenue",), ("매출액", "수익(매출액)", "영업수익", "매출", "수익")),
    "op": (("dart_OperatingIncomeLoss",), ("영업이익", "영업이익(손실)", "영업손실")),
    "net": (("ifrs-full_ProfitLoss",), ("당기순이익", "당기순이익(손실)", "분기순이익", "반기순이익", "분기순이익(손실)", "반기순이익(손실)", "연결당기순이익")),
    "assets": (("ifrs-full_Assets",), ("자산총계",)),
    "liab": (("ifrs-full_Liabilities",), ("부채총계",)),
    "equity": (("ifrs-full_Equity",), ("자본총계",)),
    "ocf": (("ifrs-full_CashFlowsFromUsedInOperatingActivities",), ("영업활동현금흐름", "영업활동으로인한현금흐름", "영업활동으로부터의현금흐름")),
}
FLOW = ("sales", "op", "net", "ocf")          # 기간 값(분기는 3개월로 바꿔야 함)
MIX_RE = re.compile(r"수수료수익|이자수익|배당금?수익|금융상품.*(이익|수익)|파생.*(이익|수익)|외환.*(이익|수익)|대출채권.*(이익|수익)|보험.*수익|유가증권.*(이익|수익)|기타의?영업수익")


def _n(v) -> int | None:
    s = str(v if v is not None else "").replace(",", "").strip()
    if s in ("", "-"):
        return None
    neg = s.startswith("(") and s.endswith(")")
    try:
        x = int(float(s.strip("()")))
    except ValueError:
        return None
    return -x if neg else x


def _f(v) -> float | None:
    m = re.search(r"-?\d+(\.\d+)?", str(v or "").replace(",", ""))
    return float(m.group()) if m else None


def _key(conn) -> str:
    k = (get_setting(conn, sources.DART_KEY) or "").strip()
    if not k:
        raise SourceError("DART 인증키가 없어서 재무·직원·주주 숫자는 빼고 봤어요")
    return k


def _dart(path: str, params: dict) -> list[dict]:
    d = _get(f"{DART}/{path}", params).json()
    if d.get("status") == "000":
        return d.get("list") or []
    if d.get("status") == "013":   # 자료 없음
        return []
    raise SourceError(f"DART: {d.get('message') or path}")


def _statement(key: str, corp: str, year: int, reprt: str) -> list[dict]:
    """연결(CFS) 먼저, 없으면 별도(OFS)."""
    for fs in ("CFS", "OFS"):
        rows = _dart("fnlttSinglAcntAll.json", {"crtfc_key": key, "corp_code": corp, "bsns_year": year, "reprt_code": reprt, "fs_div": fs})
        if rows:
            return rows
    return []


def _pick(rows: list[dict], k: str) -> dict | None:
    ids, names = ACC[k]
    want_sj = ("CF",) if k == "ocf" else ("BS",) if k in ("assets", "liab", "equity") else ("IS", "CIS")
    cands = [r for r in rows if r.get("sj_div") in want_sj]
    cands.sort(key=lambda r: (r.get("sj_div") != "IS", _n(r.get("ord")) or 0))
    for r in cands:
        if r.get("account_id") in ids:
            return r
    for nm in names:
        for r in cands:
            if re.sub(r"\s", "", r.get("account_nm") or "") == nm:
                return r
    return None


def _mix(rows: list[dict]) -> list[dict]:
    """금융회사 영업수익 구성: 손익계산서의 수수료·이자·금융상품 이익 같은 줄(같은 이름은 하나)."""
    out, seen = [], set()
    for r in rows:
        if r.get("sj_div") not in ("IS", "CIS"):
            continue
        nm = re.sub(r"\s", "", r.get("account_nm") or "")
        v = _n(r.get("thstrm_amount"))
        if not MIX_RE.search(nm) or nm in seen or not v or v <= 0:
            continue
        seen.add(nm)
        out.append({"name": nm[:20], "value": v})
    total = sum(x["value"] for x in out)
    return sorted(out, key=lambda x: -x["value"])[:8] if total else []


def annual(key: str, corp: str) -> tuple[list[dict], list[dict]]:
    """최근 사업보고서 두 번으로 6년 연간 값. [{"p": "2025", 열쇠: 값}] 옛것부터, 금융회사 수익 구성."""
    this = date.today().year
    rows, latest = [], None
    for y in (this - 1, this - 2):   # 사업보고서는 다음 해 3월쯤
        rows = _statement(key, corp, y, ANNUAL)
        if rows:
            latest = y
            break
    if not latest:
        return [], []
    years: dict[int, dict] = {}

    def take(rs, y0):
        for k in ACC:
            r = _pick(rs, k)
            if not r:
                continue
            for off, col in ((0, "thstrm_amount"), (1, "frmtrm_amount"), (2, "bfefrmtrm_amount")):
                v = _n(r.get(col))
                if v is not None:
                    years.setdefault(y0 - off, {}).setdefault(k, v)
    take(rows, latest)
    mix = _mix(rows)
    older = _statement(key, corp, latest - 3, ANNUAL)
    take(older, latest - 3)
    return [{"p": str(y), **years[y]} for y in sorted(years)][-6:], mix


# ---------------------------------------------------------------- 비상장사: 감사보고서 원문 표에서

AUDIT_TYPES = ("F002", "F001")    # 연결감사보고서 먼저, 없으면 감사보고서
AUDIT_SECTIONS = (("BS", re.compile(r"재무상태표|대차대조표")), ("CF", re.compile(r"현금흐름표")), ("IS", re.compile(r"손익계산서")))
UNITS = (("백만원", 1_000_000), ("천원", 1_000), ("원", 1))


def _clean_name(t: str) -> str:
    """「Ⅰ. 매출액(주석 3,24)」 → 「매출액」."""
    t = re.sub(r"\(\s*주(석)?[\s\d,.]*\)", "", t)
    t = re.sub(r"^[\sⅠ-Ⅻ\dIVX.\-·()（）]+", "", t)
    return re.sub(r"\s", "", t)


def _text(el) -> str:
    return re.sub(r"\s+", " ", "".join(el.itertext())).strip()


def _audit_doc(key: str, rcept_no: str) -> str:
    r = _get(f"{DART}/document.xml", {"crtfc_key": key, "rcept_no": rcept_no}, timeout=60)
    try:
        with zipfile.ZipFile(io.BytesIO(r.content)) as z:
            names = sorted(z.namelist(), key=lambda n: z.getinfo(n).file_size, reverse=True)
            return z.read(names[0]).decode("utf-8", "ignore")
    except (zipfile.BadZipFile, IndexError) as e:
        raise SourceError("감사보고서 원문을 받지 못했어요") from e


def parse_audit(doc: str) -> dict[str, tuple[int | None, int | None]]:
    """감사보고서 원문(DART 문서 XML)에서 재무제표 표를 읽어 {열쇠: (당기, 전기)}. 단위(원·천원·백만원)를 곱한다."""
    from lxml import html as lhtml
    root = lhtml.fromstring(doc.encode("utf-8")) if doc.strip() else None
    if root is None:
        return {}
    out: dict[str, tuple] = {}
    section, unit = None, 1
    names = {k: {re.sub(r"\s", "", n) for n in ACC[k][1]} for k in ACC}
    want = {"BS": ("assets", "liab", "equity"), "IS": ("sales", "op", "net"), "CF": ("ocf",)}
    for el in root.iter():
        tag = el.tag.lower() if isinstance(el.tag, str) else ""
        if tag in ("title", "p", "span", "td", "th", "te") or (tag == "table" and section is None):
            t = _text(el)
            if len(t) < 60 and not (tag in ("td", "th", "te") and section):
                for sec, rx in AUDIT_SECTIONS:
                    if rx.search(t.replace(" ", "")) and "주석" not in t:
                        section = sec
                        break
            m = re.search(r"단위\s*[:：]\s*(백만원|천원|원)", t)
            if m:
                unit = dict(UNITS)[m.group(1)]
        if tag != "table" or section is None:
            continue
        rows = [[_text(c) for c in tr if isinstance(c.tag, str) and c.tag.lower() in ("td", "th", "te", "tu")] for tr in el.iter("tr", "TR")]
        m = re.search(r"단위\s*[:：]\s*(백만원|천원|원)", _text(el))
        if m:
            unit = dict(UNITS)[m.group(1)]
        note_col = next((i for r in rows[:3] for i, c in enumerate(r) if c.replace(" ", "") == "주석"), None)
        hit = False
        for r in rows:
            if len(r) < 2:
                continue
            nm = _clean_name(r[0])
            vals = [re.sub(r"^[△▲Δ]\s*", "-", c) for i, c in enumerate(r[1:], 1) if i != note_col]
            for k in want[section]:
                if k in out or nm not in names[k]:
                    continue
                half = len(vals) // 2 or 1
                cur = [_n(v) for v in vals[:half] if _n(v) is not None]
                prev = [_n(v) for v in vals[half:] if _n(v) is not None]
                if cur:
                    out[k] = (cur[-1] * unit, prev[-1] * unit if prev else None)
                    hit = True
        if hit:
            section = None
    return out


def audit_annual(key: str, corp: str, reports: int = 3) -> list[dict]:
    """사업보고서가 없는 회사(비상장): 최근 감사보고서 원문 표에서 연간 값. 보고서 하나가 당기·전기 두 해를 준다."""
    start = (date.today() - timedelta(days=366 * (reports + 1))).strftime("%Y%m%d")
    found = []
    for ty in AUDIT_TYPES:
        found = _dart("list.json", {"crtfc_key": key, "corp_code": corp, "bgn_de": start, "pblntf_detail_ty": ty, "page_count": 30})
        if found:
            break
    years: dict[int, dict] = {}
    seen = set()
    for f in sorted(found, key=lambda f: f.get("rcept_dt") or "", reverse=True):
        m = re.search(r"\((\d{4})\.\d{2}\)", f.get("report_nm") or "")
        y = int(m.group(1)) if m else None
        if not y or y in seen:
            continue
        seen.add(y)
        try:
            vals = parse_audit(_audit_doc(key, f["rcept_no"]))
        except SourceError:
            continue
        for k, (cur, prev) in vals.items():
            if cur is not None:
                years.setdefault(y, {}).setdefault(k, cur)
            if prev is not None:
                years.setdefault(y - 1, {}).setdefault(k, prev)
        if len(seen) >= reports:
            break
    return [{"p": str(y), **years[y]} for y in sorted(years)][-6:]


def quarterly(key: str, corp: str, years: int = 3) -> list[dict]:
    """최근 3년 분기 값. 손익·현금흐름은 3개월, 재무상태는 분기 말. [{"p": "2025.3Q", …}] 옛것부터."""
    this = date.today().year
    out = []
    for y in range(this - years + 1, this + 1):
        cum: dict[str, int] = {}
        for qn, rp in ((1, Q1), (2, H1), (3, Q3), (4, ANNUAL)):
            rows = _statement(key, corp, y, rp)
            if not rows:
                continue
            q = {"p": f"{y}.{qn}Q"}
            for k in ACC:
                r = _pick(rows, k)
                if not r:
                    continue
                if k in FLOW:
                    # 누적 값(add, 현금흐름·연간은 thstrm 이 누적) − 앞 분기까지 누적
                    tot = _n(r.get("thstrm_add_amount")) if k != "ocf" and qn in (2, 3) else _n(r.get("thstrm_amount"))
                    if tot is None and k != "ocf" and qn in (2, 3) and k in cum:   # 누적 칸이 빈 보고서: 3개월 값을 그대로
                        three = _n(r.get("thstrm_amount"))
                        if three is not None:
                            q[k], cum[k] = three, cum[k] + three
                        continue
                    if tot is None:
                        continue
                    if qn == 1:
                        q[k] = tot
                    elif k in cum:
                        q[k] = tot - cum[k]
                    cum[k] = tot
                else:
                    v = _n(r.get("thstrm_amount"))
                    if v is not None:
                        q[k] = v
            if len(q) > 1:
                out.append(q)
    return out[-12:]


def employees(key: str, corp: str, last_year: int) -> list[dict]:
    """직원 수·평균 근속(년)·1인 평균 급여(원), 3년."""
    out = []
    for y in range(last_year - 2, last_year + 1):
        rows = _dart("empSttus.json", {"crtfc_key": key, "corp_code": corp, "bsns_year": y, "reprt_code": ANNUAL})
        if not rows:
            continue
        tot = [r for r in rows if re.search(r"합\s*계|총\s*계|전\s*체", f"{r.get('fo_bbm', '')}{r.get('sexdstn', '')}")]
        use = tot or rows
        head = sum(_n(r.get("sm")) or 0 for r in use)
        pay = sum(_n(r.get("fyer_salary_totamt")) or 0 for r in use)
        ten = [(_f(r.get("avrg_cnwk_sdytrn")), _n(r.get("sm")) or 0) for r in use]
        ten = [(t, w) for t, w in ten if t is not None and w]
        avg_pay = round(pay / head) if head and pay else None
        if avg_pay is None:   # 총액이 없으면 1인 평균 급여를 사람 수로 가중 평균
            ps = [(_n(r.get("jan_salary_am")), _n(r.get("sm")) or 0) for r in use]
            ps = [(p, w) for p, w in ps if p and w]
            avg_pay = round(sum(p * w for p, w in ps) / sum(w for _, w in ps)) if ps else None
        out.append({"p": str(y), "head": head or None, "pay": avg_pay,
                    "tenure": round(sum(t * w for t, w in ten) / sum(w for _, w in ten), 1) if ten else None})
    return out


def holders(key: str, corp: str, year: int) -> list[dict]:
    rows = _dart("hyslrSttus.json", {"crtfc_key": key, "corp_code": corp, "bsns_year": year, "reprt_code": ANNUAL})
    out = []
    for r in rows:
        nm = (r.get("nm") or "").strip()
        pct = _f(r.get("trmend_posesn_stock_qota_rt"))
        if not nm or pct is None or re.search(r"^계$|합\s*계", nm):
            continue
        out.append({"name": nm[:20], "rel": (r.get("relate") or "").strip()[:10], "pct": pct})
    out.sort(key=lambda x: -x["pct"])
    # 개인 이름은 지원자에게 필요 없고 그대로 둘 까닭도 없어서, 최대주주 본인 외의 개인(특수관계인)은 묶는다
    keep = out[:1] + [x for x in out[1:] if not re.fullmatch(r"[가-힣]{2,4}", x["name"])][:5]
    rest = round(sum(x["pct"] for x in out) - sum(x["pct"] for x in keep), 2)
    if rest > 0.01:
        keep.append({"name": "특수관계인 등", "rel": "", "pct": rest})
    return keep


def dividends(key: str, corp: str, year: int) -> list[dict]:
    rows = _dart("alotMatter.json", {"crtfc_key": key, "corp_code": corp, "bsns_year": year, "reprt_code": ANNUAL})
    dps = next((r for r in rows if "주당" in (r.get("se") or "") and "현금" in (r.get("se") or "") and "보통" in (r.get("stock_knd") or "보통")), None)
    pay = next((r for r in rows if "배당성향" in (r.get("se") or "")), None)
    out = []
    for off, col in ((2, "lwfr"), (1, "frmtrm"), (0, "thstrm")):
        d = _n(dps.get(col)) if dps else None
        p = _f(pay.get(col)) if pay else None
        if d is not None or p is not None:
            out.append({"p": str(year - off), "dps": d, "payout": p})
    return out


def peers(key: str, names: list[str], data_dir: Path, year: int) -> list[dict]:
    """비교할 회사 주요계정(다중회사 API 1번)."""
    rows = sources._corp_list(data_dir, key)
    found = []
    for nm in names[:5]:
        c = sources.find_corp(rows, nm)
        if c and c["code"] not in {f["code"] for f in found}:
            found.append({"code": c["code"], "name": c["name"]})
    if not found:
        return []
    data = _dart("fnlttMultiAcnt.json", {"crtfc_key": key, "corp_code": ",".join(f["code"] for f in found), "bsns_year": year, "reprt_code": ANNUAL})
    out = []
    for f in found:
        mine = [r for r in data if r.get("corp_code") == f["code"]]
        cfs = [r for r in mine if r.get("fs_div") == "CFS"] or mine
        v = {}
        for k in ("sales", "op", "net", "equity"):
            names_ = ACC[k][1]
            r = next((r for r in cfs if re.sub(r"\s", "", r.get("account_nm") or "") in names_), None)
            if r and _n(r.get("thstrm_amount")) is not None:
                v[k] = _n(r.get("thstrm_amount"))
        if v:
            out.append({"name": f["name"], **v})
    return out


def _price_items(text: str):
    """공공데이터포털 답에서 item 목록. 키 오류는 JSON 이 아니라 XML(returnAuthMsg)로 오기도 한다."""
    try:
        d = json.loads(text)
    except ValueError:
        m = re.search(r"<returnAuthMsg>([^<]+)</returnAuthMsg>", text) or re.search(r"<(?:errMsg|resultMsg)>([^<]+)<", text)
        raise SourceError(f"주가 키 오류 {m.group(1).strip() if m else '알 수 없음'}")
    try:
        head = d["response"].get("header") or {}
        if str(head.get("resultCode", "00")) not in ("00", "0"):
            raise SourceError(f"주가 키 오류 {head.get('resultMsg') or head.get('resultCode')}")
        return d["response"]["body"]["items"]["item"] or []
    except (KeyError, TypeError):
        raise SourceError("주가 답 모양이 달라요")


def prices(conn, stock: str) -> list[list]:
    """최근 3년 종가·시가총액 [["2026-11-30", 종가, 시가총액], …] 옛것부터. 키가 없으면 SourceError."""
    k = (get_setting(conn, PRICE_KEY) or "").strip()
    if not k:
        raise SourceError("주가 키가 없어서 주가는 빼고 봤어요(공공데이터포털 「금융위원회_주식시세정보」 무료 키)")
    if "%" in k:   # 포털의 Encoding 키를 넣었으면 풀어서(주소에 넣을 때 다시 인코딩됨)
        k = unquote(k)
    begin = (date.today() - timedelta(days=3 * 366)).strftime("%Y%m%d")
    params = {"serviceKey": k, "resultType": "json", "numOfRows": 1000, "pageNo": 1, "likeSrtnCd": stock, "beginBasDt": begin}
    items, why = None, ""
    for url in (PRICE_API, PRICE_API_OLD):
        try:
            items = _price_items(_get(url, params, timeout=30).text)
            break
        except SourceError as e:
            why = why or str(e)
    if items is None:
        raise SourceError(f"주가를 받지 못했어요({why}). {PRICE_HELP}")
    if isinstance(items, dict):
        items = [items]
    out = []
    for it in items:
        if str(it.get("srtnCd") or "").lstrip("A") != stock:
            continue
        b = str(it.get("basDt") or "")
        c, m = _n(it.get("clpr")), _n(it.get("mrktTotAmt"))
        if len(b) == 8 and c:
            out.append([f"{b[:4]}-{b[4:6]}-{b[6:]}", c, m])
    return sorted(out)


def collect(conn, data_dir: Path, company: str) -> dict:
    """{"name", "stock", "annual", "quarterly", "mix", "employees", "holders", "dividends", "prices", "notes"}"""
    out: dict = {"annual": [], "quarterly": [], "mix": [], "employees": [], "holders": [], "dividends": [], "prices": [], "peers": [],
                 "notes": [], "at": datetime.now().isoformat(timespec="seconds")}
    try:
        key = _key(conn)
        corp = sources.resolve(conn, sources._corp_list(data_dir, key), company)
        if not corp:
            raise SourceError(f"DART 에서 「{company}」를 찾지 못했어요. 공시 이름이 다를 수 있어요(오른쪽 「DART 회사」에서 골라 주세요)")
    except SourceError as e:
        out["notes"].append(str(e))
        return out
    out.update(name=corp["name"], stock=corp["stock"], code=corp["code"])
    for name, fn in (("annual", lambda: annual(key, corp["code"])), ("quarterly", lambda: quarterly(key, corp["code"]))):
        try:
            r = fn()
            if name == "annual":
                out["annual"], out["mix"] = r
            else:
                out["quarterly"] = r
        except SourceError as e:
            out["notes"].append(f"{'연간' if name == 'annual' else '분기'} 재무: {e}")
    if not out["annual"]:   # 사업보고서가 없는 회사(비상장): 감사보고서 원문 표로
        try:
            out["annual"] = audit_annual(key, corp["code"])
            if out["annual"]:
                out["basis"] = "audit"
                out["notes"] = [n for n in out["notes"] if not n.startswith(("연간 재무", "분기 재무"))]
                out["notes"].append("사업보고서가 없는 회사라 감사보고서 재무제표로 그렸어요(분기·직원·배당은 없어요)")
        except SourceError as e:
            out["notes"].append(f"감사보고서 재무: {e}")
    last = int(out["annual"][-1]["p"]) if out["annual"] else date.today().year - 1
    for name, fn, label in (("employees", lambda: employees(key, corp["code"], last), "직원 현황"),
                            ("holders", lambda: holders(key, corp["code"], last), "최대주주"),
                            ("dividends", lambda: dividends(key, corp["code"], last), "배당")):
        if out.get("basis") == "audit":   # 사업보고서에만 있는 자료
            continue
        try:
            out[name] = fn()
        except SourceError as e:
            out["notes"].append(f"{label}: {e}")
    if corp["stock"]:
        try:
            out["prices"] = prices(conn, corp["stock"])
        except SourceError as e:
            out["notes"].append(str(e))
    return out


def add_peers(conn, data_dir: Path, fin: dict, names: list[str]) -> None:
    if not names or not fin.get("annual"):
        return
    try:
        out = peers(_key(conn), [n for n in names if sources.norm(n) != sources.norm(fin.get("name") or "")], data_dir, int(fin["annual"][-1]["p"]))
    except SourceError as e:
        fin["notes"].append(f"비교할 회사: {e}")
        return
    me = fin["annual"][-1]
    fin["peers"] = [{"name": fin.get("name") or "이 회사", "me": True, **{k: me.get(k) for k in ("sales", "op", "net", "equity")}}] + out


# ---------------------------------------------------------------- 화면·AI 에 쓰는 계산

def ratio(a, b, scale: float = 100) -> float | None:
    return None if a is None or not b else round(a / b * scale, 1)


def summary(fin: dict | None) -> dict | None:
    """최근 연간 기준 큰 숫자(전년 대비). 화면 첫 줄·자소서 요약·회사 목록이 쓴다."""
    if not fin or not fin.get("annual"):
        return None
    a = fin["annual"]
    cur, prev = a[-1], (a[-2] if len(a) > 1 else {})

    def chg(k):
        return ratio((cur.get(k) or 0) - prev[k], abs(prev[k])) if cur.get(k) is not None and prev.get(k) else None
    emp = (fin.get("employees") or [{}])[-1]
    out = {"year": cur["p"], "sales": cur.get("sales"), "sales_chg": chg("sales"), "op": cur.get("op"), "op_chg": chg("op"),
           "margin": ratio(cur.get("op"), cur.get("sales")), "net": cur.get("net"), "net_chg": chg("net"),
           "roe": ratio(cur.get("net"), cur.get("equity")), "debt": ratio(cur.get("liab"), cur.get("equity"), 100),
           "head": emp.get("head"), "pay": emp.get("pay"), "tenure": emp.get("tenure")}
    pr = fin.get("prices") or []
    if pr and pr[-1][2]:
        cap = pr[-1][2]
        out.update(cap=cap, price=pr[-1][1], price_at=pr[-1][0], per=ratio(cap, cur.get("net"), 1) if (cur.get("net") or 0) > 0 else None,
                   pbr=ratio(cap, cur.get("equity"), 1))
    return out


def money(v) -> str:
    """원 → 「1.2조」「3,456억」「-12억」."""
    if v is None:
        return "-"
    if abs(v) >= 10 ** 12:
        return f"{v / 10 ** 12:,.1f}조"
    if abs(v) >= 10 ** 8:
        return f"{round(v / 10 ** 8):,}억"
    if abs(v) >= 10 ** 4:
        return f"{round(v / 10 ** 4):,}만"
    return f"{v:,}"


def lines(fin: dict | None) -> list[str]:
    """AI·자소서에 넣을 숫자 줄(근거 K)."""
    s = summary(fin)
    if not s:
        return []
    a = fin["annual"]
    out = ["연간 실적(원): " + " / ".join(f"{x['p']} 매출 {money(x.get('sales'))}·영업이익 {money(x.get('op'))}·순이익 {money(x.get('net'))}" for x in a[-4:])]
    pct = lambda v: "-" if v is None else f"{v:+.1f}%"
    out.append(f"{s['year']}년: 매출 전년비 {pct(s['sales_chg'])}, 영업이익률 {s['margin'] if s['margin'] is not None else '-'}%, "
               f"ROE {s['roe'] if s['roe'] is not None else '-'}%, 부채비율 {s['debt'] if s['debt'] is not None else '-'}%")
    q = fin.get("quarterly") or []
    if q:
        out.append("최근 분기: " + " / ".join(f"{x['p']} 매출 {money(x.get('sales'))}·영업이익 {money(x.get('op'))}" for x in q[-4:]))
    if fin.get("mix"):
        tot = sum(x["value"] for x in fin["mix"])
        out.append("영업수익 구성: " + ", ".join(f"{x['name']} {x['value'] / tot * 100:.0f}%" for x in fin["mix"][:6]))
    if s.get("head"):
        out.append(f"직원 {s['head']:,}명" + (f", 평균 근속 {s['tenure']}년" if s.get("tenure") else "") + (f", 1인 평균 급여 {money(s['pay'])}원" if s.get("pay") else ""))
    if s.get("cap"):
        out.append(f"시가총액 {money(s['cap'])}원 ({s['price_at']})" + (f", PER {s['per']}배" if s.get("per") else "") + (f", PBR {s['pbr']}배" if s.get("pbr") else ""))
    if fin.get("dividends"):
        d = fin["dividends"][-1]
        out.append(f"배당: {d['p']}년 주당 {d['dps'] if d['dps'] is not None else '-'}원, 배당성향 {d['payout'] if d['payout'] is not None else '-'}%")
    return out
