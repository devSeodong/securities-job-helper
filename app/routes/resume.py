"""이력서 항목: 표준표(대분류 19개 + 추가 경험)를 묶음·칸으로 보고 고친다. 지원서·양식 채우기가 이 표를 쓴다."""

from __future__ import annotations

import sqlite3

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from app.routes.pages import NAV, nav_page, templates
from app.services.ledger import items as ledger_items
from app.services.profile import resume

router = APIRouter()


@router.get("/resume", response_class=HTMLResponse)
def resume_page(request: Request):
    conn = request.app.state.db
    left = []
    try:
        resume.refresh_auto(conn)
        left = resume.adopt_answers(conn)
        from app.services.ledger import items as ledger_items
        if ledger_items.dedupe(conn):
            conn.commit()
    except sqlite3.OperationalError:   # 뒤에서 다른 작업이 쓰는 중이면 지난 값으로 보여 준다
        conn.rollback()
    flash, request.app.state.flash = request.app.state.flash, None
    groups = resume.view(conn)
    return templates.TemplateResponse(request, "resume.html", {
        "nav": NAV, "page": nav_page("/resume"), "groups": groups, "message": flash,
        "lines": sum(g["lines"] for g in groups), "filled": sum(len(g["filled"]) for g in groups),
        "total": sum(len(g["filled"]) + len(g["empty"]) for g in groups),
        "cov": resume.coverage(conn), "stale": resume.stale(conn), "sided": ledger_items.one_sided(conn),
        "answers": left, "paras": resume.paragraphs(conn),
        "built": resume.built(conn), "calls": _calls(conn),
    })


def _calls(conn) -> int:
    """「장부 새로 정리」가 부를 AI 횟수 어림."""
    from app.services.ledger import audit
    from app.services.ledger import update as ledger
    if resume.built(conn):
        return (2 * len(ledger.batches(ledger._pending(conn, "rows"))) + len(ledger.batches(ledger._pending(conn, "story")))
                + audit.pending_calls(conn))
    total = conn.execute("SELECT COALESCE(SUM(tokens), 0) FROM (SELECT DISTINCT c.text_hash, c.tokens FROM chunks c "
                         "JOIN source_files f ON f.id = c.file_id WHERE f.dup_of_id IS NULL AND f.skip = 0)").fetchone()[0]
    return 2 * max(1, -(-total // ledger.BATCH_TOKENS)) if total else 0   # 이력서 정리·경험 정리 두 번 읽는다


@router.post("/resume/build")
def build(request: Request):
    """중심 장부 정리: 안 읽은 문단(새 방식이면 모든 문단)을 장부 AI 가 표준표 줄·경험 카드로. 뒤에서 돌린다."""
    from app.services import jobs as bg
    bg.start_for(request, "resume", "AI가 자료를 읽어 장부(이력서 항목·경험 카드)를 정리하고 있어요", resume.build,
                 hint="자료 양에 따라 몇 분에서 수십 분 걸려요", short="장부 정리하는 중")
    return RedirectResponse("/resume", status_code=303)


@router.post("/resume/rebuild")
def rebuild(request: Request):
    """처음부터 다시: 모든 문단을 새로 읽는다. 경험 카드와 내가 고친 줄은 그대로."""
    from app.services import jobs as bg
    bg.start_for(request, "resume", "AI가 자료를 처음부터 다시 읽어 장부를 정리하고 있어요", resume.rebuild,
                 hint="자료 양에 따라 몇 분에서 수십 분 걸려요", short="장부 정리하는 중")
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
