"""T-07 지원 현황 (F-17)."""

from __future__ import annotations

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from app.routes.pages import NAV, nav_page, templates
from app.services import applications as apps

router = APIRouter()


@router.get("/applications", response_class=HTMLResponse)
def board(request: Request, tab: str = "all", record: int = 0):
    message = getattr(request.app.state, "flash", None)
    request.app.state.flash = None
    b = apps.board(request.app.state.db, tab if tab in ("all", "interest", "writing", "reviewing", "submitted") else "all")
    return templates.TemplateResponse(request, "applications.html", {
        "nav": NAV, "page": nav_page("/applications"), "b": b, "message": message, "record": record,
        "results": apps.RESULT_LABEL})


@router.post("/postings/{pid}/submit")
def submit(request: Request, pid: int, announce_at: str = Form("")):
    try:
        folder = apps.submit(request.app.state.db, request.app.state.paths.outputs_dir, pid, announce_at)
        request.app.state.flash = f"제출을 기록하고 그때의 자소서·작성본을 「제출본/{folder.name}」에 보관했어요."
    except ValueError as e:
        request.app.state.flash = str(e)
    return RedirectResponse("/applications", status_code=303)


@router.post("/postings/{pid}/result")
def result(request: Request, pid: int, result: str = Form(...), note: str = Form(""), announce_at: str = Form("")):
    try:
        apps.record_result(request.app.state.db, pid, result, note, announce_at)
        request.app.state.flash = f"결과를 「{apps.RESULT_LABEL[result]}」으로 적었어요."
    except ValueError:
        request.app.state.flash = "결과를 다시 골라 주세요."
    return RedirectResponse("/applications?record=1#record", status_code=303)


@router.post("/postings/{pid}/unsubmit")
def unsubmit(request: Request, pid: int):
    apps.undo_submit(request.app.state.db, pid)
    request.app.state.flash = "제출 기록을 되돌렸어요. 보관한 제출본은 그대로 남아 있어요."
    return RedirectResponse("/applications", status_code=303)
