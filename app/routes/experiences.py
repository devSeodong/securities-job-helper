"""경험 장부: 갱신 버튼, 경험 상세, 다른 값 고르기. (T-01 「내 경험」, 경험 상세)"""

from __future__ import annotations

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from starlette.concurrency import run_in_threadpool

from app.routes.pages import NAV, nav_page, templates
from app.services.notion import export as notion
from app.services.ledger import category, gaps
from app.services.ledger.update import experience_detail, ledger_view, resolve_conflict, update_ledger
from app.services.llm.providers import LLMError


router = APIRouter()


@router.get("/experiences", response_class=HTMLResponse)
def experiences_page(request: Request):
    """내 경험: 경험 카드, 자료마다 다른 값, 관심 직무별 더 필요한 경험."""
    conn = request.app.state.db
    from app.db.settings import get_setting
    flash, request.app.state.flash = request.app.state.flash, None
    return templates.TemplateResponse(request, "experiences.html", {
        "nav": NAV, "page": nav_page("/experiences"), "ledger": (lv := ledger_view(conn)), "gaps": gaps.view(conn),
        "groups": category.grouped(lv["experiences"]), "uncategorized": len(category.uncategorized(conn)),
        "watch": request.app.state.watcher.state(), "open_questions": _eq_open(conn), "message": flash,
        "notion": {"page_url": get_setting(conn, "notion.page_url"), "last_export": get_setting(conn, "notion.last_export")},
    })


@router.post("/experiences/gaps/{job}")
def job_gaps(request: Request, job: str):
    """관심 직무 하나에 AI 1번. 뒤에서 돌려서 다른 화면으로 가도 계속된다."""
    from app.services import jobs as bg
    if job not in gaps.jobs(request.app.state.db):
        return RedirectResponse("/experiences", status_code=303)

    def work(conn):
        gaps.analyze(conn, job)
        return f"{job} 직무에 더 필요한 경험을 살펴봤어요."

    bg.start_for(request, f"gaps:{job}", f"AI가 {job} 직무에 더 필요한 경험을 살펴보고 있어요", work, short=f"{job} 살펴보는 중")
    return RedirectResponse(f"/experiences#gap-{job}", status_code=303)


@router.post("/experiences/categorize")
def categorize(request: Request):
    """분류가 없는 경험 카드를 AI 1번으로 나눈다(예전에 만든 카드용). 뒤에서 돌린다."""
    from app.services import jobs as bg
    from app.services.ledger import category

    def work(conn):
        n = category.classify(conn)
        return f"경험 {n}개를 분류했어요." if n else "새로 나눌 경험이 없어요."

    bg.start_for(request, "category", "AI가 경험 카드를 분류하고 있어요", work, hint="보통 20~40초 걸려요", short="경험 분류하는 중")
    return RedirectResponse("/experiences", status_code=303)


@router.post("/experiences/{exp_id}/category")
def change_category(request: Request, exp_id: int, category: str = Form(...)):
    from app.services.ledger import category as cat
    try:
        cat.set_category(request.app.state.db, exp_id, category)
        request.app.state.flash = f"「{category}」로 옮겼어요."
    except ValueError:
        pass
    return RedirectResponse(f"/experiences/{exp_id}", status_code=303)


@router.post("/experiences/refresh")
async def refresh(request: Request):
    watcher = request.app.state.watcher
    if watcher.running:
        watcher.request_ledger()
        request.app.state.flash = "경험 장부를 갱신하고 있어요. 끝나면 화면이 저절로 바뀌어요."
    else:  # 감시가 꺼져 있으면(테스트 등) 바로 한다
        s = await run_in_threadpool(update_ledger, request.app.state.db)
        request.app.state.flash = s.error or (
            f"문단 {s.classified}개를 분류했어요. 새 경험 {s.new_experiences}개"
            + (f", 확인할 다른 값 {s.conflicts}개" if s.conflicts else "") + "."
        )
    return RedirectResponse("/experiences", status_code=303)


@router.get("/experiences/gaps/{job}", response_class=HTMLResponse)
def gap_detail(request: Request, job: str):
    """직무 하나의 강점·더 필요한 경험 자세히. 목록 화면에는 키워드만 둔다."""
    g = gaps.detail(request.app.state.db, job)
    if g is None:
        return RedirectResponse("/experiences", status_code=303)
    flash, request.app.state.flash = request.app.state.flash, None
    return templates.TemplateResponse(request, "gap_detail.html",
                                      {"nav": NAV, "page": nav_page("/experiences"), "g": g, "message": flash})


@router.get("/experiences/{exp_id}", response_class=HTMLResponse)
def detail(request: Request, exp_id: int):
    e = experience_detail(request.app.state.db, exp_id)
    if e is None:
        return RedirectResponse("/experiences", status_code=303)
    return templates.TemplateResponse(request, "experience.html", {"nav": NAV, "page": nav_page("/experiences"), "e": e,
                                                               "categories": category.CATEGORIES})


@router.post("/experience-conflicts/{conflict_id}/resolve")
def resolve(request: Request, conflict_id: int, use_new: int = Form(...)):
    try:
        exp_id = resolve_conflict(request.app.state.db, conflict_id, bool(use_new))
    except KeyError:
        return RedirectResponse("/materials", status_code=303)
    return RedirectResponse(f"/experiences/{exp_id}", status_code=303)


@router.post("/experiences/export-notion")
def export_notion(request: Request):
    """F-28. 노션이 연결돼 있지 않아도 데이터 폴더 outputs/ 에 마크다운은 남긴다. 뒤에서 돌린다."""
    from app.routes.settings import refresher
    from app.services import jobs as bg
    paths = request.app.state.paths

    def work(conn):
        r = notion.export(conn, paths.outputs_dir, refresher=refresher(paths.data_dir))
        if r.notion_url:
            return f"경험 {r.count}개를 노션에 올렸어요."
        if r.error == "노션이 아직 연결되지 않았어요.":
            return (f"노션이 아직 연결되지 않아서 파일로만 저장했어요({r.markdown_path}). "
                    "설정에서 노션을 연결하면 바로 올릴 수 있어요.")
        return f"{r.error} 파일로는 저장해 뒀어요({r.markdown_path})."

    bg.start_for(request, "notion", "노션에 경험 카드를 올리고 있어요", work, hint="보통 10~30초 걸려요", short="노션에 올리는 중")
    return RedirectResponse("/experiences", status_code=303)


def _eq_open(conn) -> int:
    from app.routes.materials import eq_open
    return eq_open(conn)

