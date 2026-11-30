"""이력서 항목: 표준표(대분류 19개 + 추가 경험)를 묶음·칸으로 보고 고친다. 지원서·양식 채우기가 이 표를 쓴다."""

from __future__ import annotations

import sqlite3

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from app.routes.pages import NAV, nav_page, templates
from app.services.profile import resume

router = APIRouter()


@router.get("/resume", response_class=HTMLResponse)
def resume_page(request: Request):
    conn = request.app.state.db
    left = []
    try:
        resume.refresh_auto(conn)
        left = resume.adopt_answers(conn)
    except sqlite3.OperationalError:   # 뒤에서 다른 작업이 쓰는 중이면 지난 값으로 보여 준다
        conn.rollback()
    flash, request.app.state.flash = request.app.state.flash, None
    groups = resume.view(conn)
    return templates.TemplateResponse(request, "resume.html", {
        "nav": NAV, "page": nav_page("/resume"), "groups": groups, "message": flash,
        "lines": sum(g["lines"] for g in groups), "filled": sum(len(g["filled"]) for g in groups),
        "total": sum(len(g["filled"]) + len(g["empty"]) for g in groups),
        "cov": resume.coverage(conn), "stale": resume.stale(conn),
        "answers": left, "paras": resume.paragraphs(conn),
        "built": bool(conn.execute("SELECT 1 FROM settings WHERE key = 'resume.hash'").fetchone()),
    })


@router.post("/resume/build")
def build(request: Request):
    """경험 카드를 표준표로 나눈다(대분류 가르기 1번 + 대분류마다 1번). 뒤에서 돌린다."""
    from app.services import jobs as bg
    bg.start_for(request, "resume", "AI가 자료와 경험 카드를 이력서 항목으로 나누고 있어요", resume.build,
                 hint="대분류마다 AI를 불러서 2~5분 걸려요", short="이력서 항목 정리하는 중")
    return RedirectResponse("/resume", status_code=303)


@router.post("/resume/save")
async def save(request: Request):
    form = await request.form()
    section = str(form.get("_section") or "")
    if section not in resume.SECTIONS:
        return RedirectResponse("/resume", status_code=303)
    item_id = int(form.get("_id") or 0) or None
    resume.save_item(request.app.state.db, item_id, section, {c: form.get(c, "") for c in resume.cols(section)})
    request.app.state.flash = "저장했어요. 지원서 채울 때 이 값을 써요."
    return RedirectResponse("/resume", status_code=303)


@router.post("/resume/item/{item_id}/delete")
def delete(request: Request, item_id: int):
    resume.delete_item(request.app.state.db, item_id)
    request.app.state.flash = "지웠어요. 다시 정리해도 살아나지 않아요."
    return RedirectResponse("/resume", status_code=303)
