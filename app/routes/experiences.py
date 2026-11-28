"""경험 장부: 갱신 버튼, 경험 상세, 다른 값 고르기. (T-01 「내 경험」, 경험 상세)"""

from __future__ import annotations

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from starlette.concurrency import run_in_threadpool

from app.routes.pages import NAV, nav_page, templates
from app.services.notion import export as notion
from app.services.ledger.update import experience_detail, resolve_conflict, update_ledger

router = APIRouter()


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
    return RedirectResponse("/materials", status_code=303)


@router.get("/experiences/{exp_id}", response_class=HTMLResponse)
def detail(request: Request, exp_id: int):
    e = experience_detail(request.app.state.db, exp_id)
    if e is None:
        return RedirectResponse("/materials", status_code=303)
    return templates.TemplateResponse(request, "experience.html", {"nav": NAV, "page": nav_page("/materials"), "e": e})


@router.post("/experience-conflicts/{conflict_id}/resolve")
def resolve(request: Request, conflict_id: int, use_new: int = Form(...)):
    try:
        exp_id = resolve_conflict(request.app.state.db, conflict_id, bool(use_new))
    except KeyError:
        return RedirectResponse("/materials", status_code=303)
    return RedirectResponse(f"/experiences/{exp_id}", status_code=303)


@router.post("/experiences/export-notion")
async def export_notion(request: Request):
    """F-28. 노션이 연결돼 있지 않아도 데이터 폴더 outputs/ 에 마크다운은 남긴다."""
    from app.routes.settings import refresher
    paths = request.app.state.paths
    r = await run_in_threadpool(notion.export, request.app.state.db, paths.outputs_dir,
                                refresher=refresher(paths.data_dir))
    if r.notion_url:
        request.app.state.flash = f"경험 {r.count}개를 노션에 올렸어요."
    elif r.error == "노션이 아직 연결되지 않았어요.":
        request.app.state.flash = (f"노션이 아직 연결되지 않아서 파일로만 저장했어요({r.markdown_path}). "
                                   "설정에서 노션을 연결하면 바로 올릴 수 있어요.")
    else:
        request.app.state.flash = f"{r.error} 파일로는 저장해 뒀어요({r.markdown_path})."
    return RedirectResponse("/materials", status_code=303)
