"""이력서 항목: 학력·경력·프로젝트·어학·자격·수상·교육 … 을 칸으로 보고 고친다. 지원서·양식 채우기가 이 표를 쓴다."""

from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from app.routes.pages import NAV, nav_page, templates
from app.services.profile import resume

router = APIRouter()

# 화면에서 한 줄을 짧게 보여 줄 때 쓰는 칸(앞에서부터 값이 있는 것 3개)
MAIN = {
    "education": ("level", "school", "major", "end"), "career": ("company", "department", "position", "start"),
    "project": ("name", "role", "start"), "lang_test": ("test", "score", "date"),
    "lang_skill": ("language", "speaking", "reading"), "license": ("name", "issuer", "date"),
    "software": ("name", "level", "period"), "award": ("name", "org", "date"), "course": ("name", "org", "hours"),
    "activity": ("name", "role", "start"), "oversea": ("country", "purpose", "start"),
    "military": ("status", "branch", "rank"),
}


def _view(conn) -> list[dict]:
    out = []
    for sec, (title, cols) in resume.SECTIONS.items():
        rows = []
        for it in resume.items(conn)[sec]:
            if it["_source"] == "hidden":
                continue
            main = [it[c] for c in MAIN[sec] if it.get(c)][:3]
            empty = [label for c, label in cols if not it.get(c)]
            rows.append({"id": it["_id"], "source": it["_source"], "main": main, "empty": empty,
                         "cells": [{"col": c, "label": label, "value": it.get(c, "")} for c, label in cols]})
        out.append({"key": sec, "title": title, "rows": rows, "cols": cols, "ai": sec in resume.AI_SECTIONS})
    return out


@router.get("/resume", response_class=HTMLResponse)
def resume_page(request: Request):
    conn = request.app.state.db
    resume.refresh_auto(conn)
    flash, request.app.state.flash = request.app.state.flash, None
    secs = _view(conn)
    return templates.TemplateResponse(request, "resume.html", {
        "nav": NAV, "page": nav_page("/resume"), "sections": secs, "message": flash,
        "filled": sum(1 for s in secs if s["rows"]), "lines": sum(len(s["rows"]) for s in secs),
        "stale": resume.stale(conn), "built": bool(conn.execute(
            "SELECT 1 FROM settings WHERE key = 'resume.hash'").fetchone()),
        "cards": conn.execute("SELECT COUNT(*) FROM experiences WHERE status = 'ok'").fetchone()[0],
    })


@router.post("/resume/build")
def build(request: Request):
    """경험 카드를 이력서 묶음으로 나눈다(AI 1번). 뒤에서 돌린다."""
    from app.services import jobs as bg
    bg.start_for(request, "resume", "AI가 경험 카드를 이력서 항목으로 나누고 있어요", resume.build,
                 hint="보통 30초~1분 걸려요", short="이력서 항목 정리하는 중")
    return RedirectResponse("/resume", status_code=303)


@router.post("/resume/{section}/save")
async def save(request: Request, section: str):
    if section not in resume.SECTIONS:
        return RedirectResponse("/resume", status_code=303)
    form = await request.form()
    item_id = int(form.get("id") or 0) or None
    resume.save_item(request.app.state.db, item_id, section, {c: form.get(c, "") for c in resume.cols(section)})
    request.app.state.flash = "저장했어요. 지원서 채울 때 이 값을 써요."
    return RedirectResponse(f"/resume#sec-{section}", status_code=303)


@router.post("/resume/item/{item_id}/delete")
def delete(request: Request, item_id: int):
    resume.delete_item(request.app.state.db, item_id)
    request.app.state.flash = "지웠어요. 다시 정리해도 살아나지 않아요."
    return RedirectResponse("/resume", status_code=303)
