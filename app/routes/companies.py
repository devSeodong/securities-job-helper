"""회사 분석(SWOT). 회사마다 하나 만들고, 「최신화」로 뉴스·공시를 다시 읽어 새로 만든다."""

from __future__ import annotations

import json

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from app.db.settings import get_setting, set_setting
from app.routes.pages import NAV, nav_page, templates
from app.services import jobs as bg, stories
from app.services.josa import attach
from app.services.company import fin, recent, report, sources, swot

router = APIRouter()
BACK = "/companies"


def _flash(request: Request):
    msg = getattr(request.app.state, "flash", None)
    request.app.state.flash = None
    return msg


@router.get(BACK, response_class=HTMLResponse)
def companies_page(request: Request):
    conn = request.app.state.db
    items = swot.all_companies(conn)
    page = dict(nav_page(BACK))
    made = sum(1 for c in items if c["swot"] and c["swot"]["md"])
    if items:
        page["headline"] = f"회사 {len(items)}곳 중 {made}곳을 분석했어요" if made else f"공고에 나온 회사가 {len(items)}곳 있어요"
    return templates.TemplateResponse(request, "companies.html", {
        "nav": NAV, "page": page, "items": items, "message": _flash(request), "stories": stories.all_stories(conn),
        "has_dart": bool(get_setting(conn, sources.DART_KEY))})


@router.post(BACK + "/open")
def open_company(request: Request, company: str = Form(...), refresh: str = Form(""), report: str = Form(""), both: str = Form("")):
    """공고 화면·목록에서: 회사 분석 화면으로(없으면 만든다). refresh 면 SWOT 최신화, report 면 기업 분석, both 면 둘 다."""
    if both:
        refresh = report = "1"
    try:
        sid = swot.get_or_create(request.app.state.db, company)
    except ValueError as e:
        request.app.state.flash = str(e)
        return RedirectResponse(BACK, status_code=303)
    if refresh:
        _start(request, sid)
    if report:
        _start_report(request, sid)
    return RedirectResponse(f"{BACK}/{sid}" + ("?tab=swot" if refresh and not report else ""), status_code=303)


@router.post(BACK + "/price-key")
def price_key(request: Request, key: str = Form(""), clear: str = Form(""), back: str = Form(BACK)):
    conn = request.app.state.db
    if clear:
        set_setting(conn, fin.PRICE_KEY, "")
        msg = "주가 키를 지웠어요."
    elif key.strip():
        set_setting(conn, fin.PRICE_KEY, key.strip())
        msg = "주가 키를 저장했어요. 다음 기업 분석부터 주가도 받아요."
    else:
        msg = "키를 넣어 주세요."
    conn.commit()
    request.app.state.flash = msg
    return RedirectResponse(back if back.startswith("/companies") else BACK, status_code=303)


def _dart_pick_view(request: Request, sw: dict, dq: str) -> dict | None:
    """DART 에서 이 회사를 못 찾았을 때 고를 보기(받아 둔 회사 목록만, 화면을 그릴 때 내려받지 않음)."""
    conn = request.app.state.db
    if not get_setting(conn, sources.DART_KEY):
        return None
    rows = sources.cached_corps(request.app.state.paths.data_dir)
    if not rows:
        return None
    hit = sources.resolve(conn, rows, sw["company"])
    if hit and not dq:
        return {"found": hit} if json.loads(get_setting(conn, sources.DART_PICK) or "{}").get(sources.norm(sw["company"])) else None
    q = dq.strip() or sw["company"]
    return {"found": hit, "q": q, "list": sources.candidates(rows, q)}


@router.post(BACK + "/{sid}/dart-pick")
def dart_pick(request: Request, sid: int, code: str = Form("")):
    conn = request.app.state.db
    sw = swot.get(conn, sid)
    sources.pick(conn, sw["company"], code)
    if code:
        request.app.state.flash = "DART 회사를 정했어요. 이 회사로 기업 분석을 다시 만들어요."
        _start_report(request, sid)
    else:
        request.app.state.flash = "고른 DART 회사를 풀었어요."
    return RedirectResponse(f"{BACK}/{sid}", status_code=303)


@router.get(BACK + "/{sid}", response_class=HTMLResponse)
def company_page(request: Request, sid: int, edit: int = 0, tab: str = "report", full: int = 0, print: int = 0, dq: str = ""):
    conn = request.app.state.db
    try:
        sw = swot.get(conn, sid)
    except KeyError:
        return RedirectResponse(BACK, status_code=303)
    page = dict(nav_page(BACK))
    tab = "swot" if tab == "swot" else "report"
    made = sw["report_md"] if tab == "report" else sw["md"]
    if tab == "report" and not made and sw.get("report_sources_json"):
        made = True
    page["headline"] = f"{sw['company']} {'기업 분석' if tab == 'report' else 'SWOT'}" if made else f"{attach(sw['company'], '은')} 아직 {'기업 분석' if tab == 'report' else 'SWOT 분석'} 전이에요"
    n = sw["norm"]
    posts = [dict(r) for r in conn.execute("SELECT id, company, title FROM postings ORDER BY id DESC") if swot.key(conn, r["company"]) == n]
    others = [c["company"] for c in swot.all_companies(conn) if swot.key(conn, c["company"]) != n]
    return templates.TemplateResponse(request, "company.html", {
        "nav": NAV, "page": page, "sw": sw, "tab": tab, "history": swot.history(conn, sid, tab),
        "links": report.links(sw["company"]) if tab == "report" else swot.links(sw["company"]),
        "rsrc": report.view_sources(sw), "financial": report.is_financial(sw["company"]),
        "rd": report.dashboard(sw), "full": bool(full or edit), "print": bool(print), "has_price": bool(get_setting(conn, fin.PRICE_KEY)),
        "postings": posts, "edit": bool(edit), "stories": stories.all_stories(conn, sw["company"]), "others": others, "merged": swot.names_of(conn, sid),
        "has_dart": bool(get_setting(conn, sources.DART_KEY)), "recent": recent.view(sw), "dpick": _dart_pick_view(request, sw, dq), "message": _flash(request)})


def _start(request: Request, sid: int, web: bool = False) -> None:
    data_dir = request.app.state.paths.data_dir
    provider = getattr(request.app.state, "llm_provider", None)
    if web:
        bg.start_for(request, f"swot:{sid}", "AI가 웹을 직접 찾아 읽으며 회사 분석을 만들고 있어요",
                     lambda conn: swot.deep(conn, data_dir, sid, provider),
                     hint="기사·IR 자료를 여러 번 찾아 읽어요. 보통 3~10분", short="심층 웹 서치 중")
        return
    bg.start_for(request, f"swot:{sid}", "회사 분석을 최신 자료로 만들고 있어요",
                 lambda conn: swot.refresh(conn, data_dir, sid, provider),
                 hint="뉴스·공시를 읽고 AI가 정리해요. 보통 30초~1분", short="회사 분석 중")


@router.post(BACK + "/{sid}/refresh")
def refresh(request: Request, sid: int):
    _start(request, sid)
    return RedirectResponse(f"{BACK}/{sid}?tab=swot", status_code=303)


@router.post(BACK + "/{sid}/recent")
def recent_news(request: Request, sid: int, tab: str = Form("report")):
    provider = getattr(request.app.state, "llm_provider", None)
    bg.start_for(request, f"recent:{sid}", "AI가 웹에서 최근 30일 소식을 찾고 있어요",
                 lambda conn: recent.find(conn, sid, provider),
                 hint="기사·커뮤니티 반응을 찾아 읽어요. 보통 2~5분", short="최근 소식 찾는 중")
    tab = "swot" if tab == "swot" else "report"     # 누른 탭에 그대로 머문다(최근 소식은 두 탭 다 오른쪽에 있음)
    return RedirectResponse(f"{BACK}/{sid}?tab={tab}#recent", status_code=303)


@router.post(BACK + "/{sid}/deep")
def deep(request: Request, sid: int):
    _start(request, sid, web=True)
    return RedirectResponse(f"{BACK}/{sid}?tab=swot", status_code=303)


def _start_report(request: Request, sid: int, web: bool = False) -> None:
    data_dir = request.app.state.paths.data_dir
    provider = getattr(request.app.state, "llm_provider", None)
    if web:
        bg.start_for(request, f"report:{sid}", "AI가 웹을 직접 찾아 읽으며 기업 분석을 만들고 있어요",
                     lambda conn: report.make(conn, data_dir, sid, provider, web=True),
                     hint="리포트·자본시장 기사를 여러 번 찾아 읽어요. 보통 3~10분", short="기업 분석 웹 서치 중")
        return
    bg.start_for(request, f"report:{sid}", "기업 분석을 만들고 있어요",
                 lambda conn: report.make(conn, data_dir, sid, provider),
                 hint="뉴스·자본시장 기사·공시·재무를 읽고 AI가 정리해요. 보통 30초~1분", short="기업 분석 중")


@router.post(BACK + "/{sid}/report")
def make_report(request: Request, sid: int):
    _start_report(request, sid)
    return RedirectResponse(f"{BACK}/{sid}?tab=report", status_code=303)


@router.post(BACK + "/{sid}/report/deep")
def deep_report(request: Request, sid: int):
    _start_report(request, sid, web=True)
    return RedirectResponse(f"{BACK}/{sid}?tab=report", status_code=303)


@router.post(BACK + "/{sid}/report/md")
def save_report_md(request: Request, sid: int, md: str = Form("")):
    try:
        changed = report.save_md(request.app.state.db, sid, md)
    except KeyError:
        return RedirectResponse(BACK, status_code=303)
    request.app.state.flash = "고친 기업 분석을 저장했어요. 앞 글은 기록에 남겼어요." if changed else "바뀐 곳이 없어요."
    return RedirectResponse(f"{BACK}/{sid}?tab=report&full=1", status_code=303)


@router.post(BACK + "/{sid}/md")
def save_md(request: Request, sid: int, md: str = Form("")):
    try:
        changed = swot.save_md(request.app.state.db, sid, md)
    except KeyError:
        return RedirectResponse(BACK, status_code=303)
    request.app.state.flash = "고친 분석을 저장했어요. 앞 글은 기록에 남겼어요." if changed else "바뀐 곳이 없어요."
    return RedirectResponse(f"{BACK}/{sid}?tab=swot", status_code=303)


@router.post(BACK + "/{sid}/restore/{hid}")
def restore(request: Request, sid: int, hid: int):
    try:
        part = swot.restore(request.app.state.db, sid, hid)
    except KeyError:
        return RedirectResponse(f"{BACK}/{sid}", status_code=303)
    request.app.state.flash = "그 버전으로 되돌렸어요. 지금 글은 기록에 남겼어요."
    return RedirectResponse(f"{BACK}/{sid}" + ("?tab=report&full=1" if part == "report" else "?tab=swot"), status_code=303)


@router.post(BACK + "/dart-key")
def dart_key(request: Request, key: str = Form(""), clear: str = Form(""), back: str = Form(BACK)):
    conn = request.app.state.db
    if clear:
        set_setting(conn, sources.DART_KEY, "")
        msg = "DART 인증키를 지웠어요."
    elif key.strip():
        set_setting(conn, sources.DART_KEY, key.strip())
        msg = "DART 인증키를 저장했어요. 다음 최신화부터 공시·재무도 읽어요."
    else:
        msg = "인증키를 넣어 주세요."
    conn.commit()
    request.app.state.flash = msg
    return RedirectResponse(back if back.startswith("/companies") else BACK, status_code=303)


@router.post(BACK + "/{sid}/merge")
def merge(request: Request, sid: int, other: str = Form(...)):
    try:
        swot.merge(request.app.state.db, sid, other)
    except KeyError:
        return RedirectResponse(BACK, status_code=303)
    request.app.state.flash = f"「{other}」를 같은 회사로 합쳤어요. 다음 공고에 이 이름이 나와도 여기로 모여요."
    return RedirectResponse(f"{BACK}/{sid}", status_code=303)


@router.post(BACK + "/{sid}/split")
def split(request: Request, sid: int, other: str = Form(...)):
    swot.split(request.app.state.db, other)
    request.app.state.flash = "다른 회사로 뗐어요."
    return RedirectResponse(f"{BACK}/{sid}", status_code=303)


# ---------------------------------------------------------------- 합격 수기(F-30): 확장으로 넣은 글을 보고 회사에 묶는다

@router.get("/stories/{sid}", response_class=HTMLResponse)
def story_page(request: Request, sid: int):
    conn = request.app.state.db
    try:
        s = stories.get(conn, sid)
    except KeyError:
        return RedirectResponse(BACK, status_code=303)
    page = dict(nav_page(BACK))
    page["headline"] = s["title"] or "합격 수기"
    sw = swot.find(conn, s["company"]) if s["company"] else None
    names = [c["company"] for c in swot.all_companies(conn)]
    from app.services import storyref
    row = conn.execute("SELECT body, parsed_json, parsed_hash FROM success_stories WHERE id = ?", (sid,)).fetchone()
    return templates.TemplateResponse(request, "story.html", {
        "parsed": storyref.parsed(row), "parse_busy": bg.running("stories") or bg.running(f"story:{sid}"),
        "nav": NAV, "page": page, "s": s, "parts": stories.sections(conn, s), "sw": sw, "names": names,
        "message": _flash(request)})


@router.post("/stories/{sid}/company")
def story_company(request: Request, sid: int, company: str = Form("")):
    stories.set_company(request.app.state.db, sid, company)
    request.app.state.flash = f"「{company}」 수기로 묶었어요." if company.strip() else "회사 묶음을 풀었어요."
    return RedirectResponse(f"/stories/{sid}", status_code=303)


@router.post("/stories/parse")
def story_parse(request: Request, ids: str = Form(""), next: str = Form(BACK)):
    """수기들의 자소서 문항·구성을 정리한다(수기마다 AI 1번, 본문이 그대로면 다시 안 부름)."""
    from app.services import storyref
    todo = [int(x) for x in ids.split(",") if x.strip().isdigit()] or storyref.unparsed(request.app.state.db)

    def work(conn) -> str:
        n = sum(len(storyref.parse(conn, sid)["items"]) for sid in todo)
        return f"합격 수기 {len(todo)}개에서 자소서 문항 {n}개를 찾았어요."

    bg.start_for(request, "stories", "AI가 합격 수기의 자소서 문항을 정리하고 있어요", work,
                 hint="수기 하나에 보통 20~40초", short="수기 정리 중")
    return RedirectResponse(next if next.startswith("/") else BACK, status_code=303)


@router.post("/stories/{sid}/delete")
def story_delete(request: Request, sid: int):
    stories.remove(request.app.state.db, request.app.state.paths.data_dir, sid)
    request.app.state.flash = "합격 수기를 지웠어요."
    return RedirectResponse(BACK + "#stories", status_code=303)


@router.get("/stories/{sid}/files/{name}")
def story_file(request: Request, sid: int, name: str):
    from fastapi.responses import FileResponse
    try:
        s = stories.get(request.app.state.db, sid)
    except KeyError:
        return RedirectResponse(BACK, status_code=303)
    if name not in {f["name"] for f in s["files"]}:
        return RedirectResponse(f"/stories/{sid}", status_code=303)
    path = request.app.state.paths.data_dir / "stories" / str(sid) / name
    return FileResponse(path, filename=name) if path.exists() else RedirectResponse(f"/stories/{sid}", status_code=303)
