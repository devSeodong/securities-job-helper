"""F-05·F-06 공고 자동 모으기(T-02): 새로 찾은 공고 목록, 모으는 곳(사람인 access-key·증권사 채용 페이지) 설정."""

from __future__ import annotations

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from starlette.concurrency import run_in_threadpool

from app.routes.pages import NAV, nav_page, templates
from app.services import jobs as bg
from app.services.postings import collect
from app.services.postings.fetch import FetchError

router = APIRouter()
BACK = "/postings/found"


def _flash(request: Request):
    msg = getattr(request.app.state, "flash", None)
    request.app.state.flash = None
    return msg


def _say(request: Request, msg: str, to: str = BACK):
    request.app.state.flash = msg
    return RedirectResponse(to, status_code=303)


@router.get(BACK, response_class=HTMLResponse)
def found_page(request: Request):
    v = collect.view(request.app.state.db)
    page = dict(nav_page("/"))
    if not (v["has_key"] or v["pages"]):
        page["headline"] = "공고를 모을 곳을 알려 주세요"
        page["sub"] = "사람인 access-key 나 증권사 채용 페이지를 넣으면 하루 1번 새 공고를 찾아요"
    elif v["items"]:
        page["headline"] = f"새로 찾은 공고가 {len(v['items'])}개 있어요"
        page["sub"] = "볼 공고는 「공고로 저장」, 아닌 건 「안 볼래요」를 눌러 주세요"
    else:
        page["headline"] = "새로 찾은 공고가 없어요"
    return templates.TemplateResponse(request, "found.html", {"nav": NAV, "page": page, "v": v,
                                                              "message": _flash(request)})


def start_run(request: Request) -> None:
    bg.start_for(request, "collect", "새 공고를 찾고 있어요", lambda conn: collect.run(conn),
                 hint="모을 곳마다 몇 초씩 걸려요", short="공고 찾는 중")


@router.post(BACK + "/run")
def run_now(request: Request):
    start_run(request)
    return RedirectResponse(BACK, status_code=303)


@router.post(BACK + "/{fid}/save")
async def save(request: Request, fid: int):
    from app.routes.postings import _ocr
    conn = request.app.state.db
    try:
        pid, msg = await run_in_threadpool(collect.save, conn, fid, None, _ocr(conn))
    except KeyError:
        return _say(request, "그 공고를 찾지 못했어요.")
    except FetchError as e:
        return _say(request, f"{e} 공고 링크를 열어 본문을 복사해 「공고 넣기」에 붙여 넣어도 돼요.")
    request.app.state.flash = msg
    return RedirectResponse(f"/postings/{pid}", status_code=303)


@router.post(BACK + "/{fid}/hide")
def hide(request: Request, fid: int):
    collect.hide(request.app.state.db, fid)
    return RedirectResponse(BACK, status_code=303)


@router.post(BACK + "/pages")
def add_page(request: Request, name: str = Form(""), url: str = Form("")):
    try:
        return _say(request, collect.add_page(request.app.state.db, name, url), BACK + "#where")
    except collect.CollectError as e:
        return _say(request, str(e), BACK + "#where")


@router.post(BACK + "/pages/remove")
def remove_page(request: Request, url: str = Form(...)):
    collect.remove_page(request.app.state.db, url)
    return _say(request, "채용 페이지를 뺐어요. 이미 찾은 공고는 그대로 남아요.", BACK + "#where")


@router.post(BACK + "/api")
def set_api(request: Request, key: str = Form(""), keywords: str = Form(""), clear: str = Form("")):
    conn = request.app.state.db
    if clear:
        collect.set_api(conn, "", keywords or ",".join(collect.keywords(conn)))
        return _say(request, "사람인 access-key 를 지웠어요.", BACK + "#where")
    collect.set_api(conn, key if key.strip() else None, keywords)
    return _say(request, "사람인 설정을 저장했어요." if key.strip() or collect.view(conn)["has_key"]
                else "검색 낱말을 저장했어요. 사람인 access-key 를 넣으면 공고를 받아 와요.", BACK + "#where")


@router.post(BACK + "/auto")
def set_auto(request: Request):
    from app.db.settings import get_setting, set_setting
    conn = request.app.state.db
    on = get_setting(conn, collect.AUTO, True) is not False
    set_setting(conn, collect.AUTO, not on)
    return _say(request, "하루 1번 저절로 찾기를 껐어요." if on else "하루 1번 저절로 찾기를 켰어요.", BACK + "#where")
