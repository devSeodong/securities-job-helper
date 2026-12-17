"""이력서 항목: 표준표(대분류 19개 + 추가 경험)를 묶음·칸으로 보고 고친다. 지원서·양식 채우기가 이 표를 쓴다."""

from __future__ import annotations

import sqlite3

from fastapi import APIRouter, Request, HTTPException
from fastapi.responses import JSONResponse, HTMLResponse, RedirectResponse

from app.routes.pages import NAV, nav_page, templates
from app.services.ledger import items as ledger_items
from app.services.profile import resume

router = APIRouter()


@router.get("/ledger/evidence/{kind}/{target}", response_class=HTMLResponse)
def value_evidence(request: Request, kind: str, target: int):
    from app.services.ledger import evidence
    if kind not in evidence.TARGETS:
        raise HTTPException(404)
    conn = request.app.state.db
    try:
        if kind == "item":   # 화면의 한 줄이 품은 장부 줄(앱이 옮긴 줄 + AI 줄)의 근거를 함께
            current, ids = resume.record(conn, target)
            fields = evidence.view_record(conn, kind, current, ids)
            title = conn.execute("SELECT section FROM resume_items WHERE id = ?", (target,)).fetchone()[0]
        else:
            fields = evidence.view(conn, kind, target)
            title = conn.execute("SELECT title FROM experiences WHERE id = ?", (target,)).fetchone()[0]
    except KeyError:
        raise HTTPException(404)
    return templates.TemplateResponse(request, "value_evidence.html", {
        "nav": NAV, "page": nav_page("/resume"), "fields": fields,
        "labels": evidence.LABELS, "sources": evidence.SOURCES, "names": evidence.field_names(kind),
        "title": title, "counts": evidence.counts(fields),
        "back": f"/resume#item-{target}" if kind == "item" else f"/experiences/{target}",
    })


@router.get("/resume", response_class=HTMLResponse)
def resume_page(request: Request):
    from app.services.ledger import links
    conn = request.app.state.db
    left = []
    try:
        resume.refresh_auto(conn)
        left = resume.adopt_answers(conn)
        from app.services.ledger import items as ledger_items
        if ledger_items.dedupe(conn) + ledger_items.hide_nameless(conn):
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
        "built": resume.built(conn), "twins": resume.candidates(conn),
        "link_candidates": links.pending(conn),
    })


def start_build(request: Request) -> None:
    """장부 새로 정리: 안 읽은 문단(새 방식이 처음이면 모든 문단)을 장부 AI 가 표준표 줄·경험 카드로. 뒤에서 돌린다.
    왼쪽 메뉴 아래 버튼·내 경험·이력서 항목 알림이 모두 이것 하나를 부른다."""
    from app.services import jobs as bg
    bg.start_for(request, "resume", "AI가 자료를 읽어 장부(이력서 항목·경험 카드)를 정리하고 있어요", resume.build,
                 hint="자료 양에 따라 몇 분에서 수십 분 걸려요", short="장부 정리하는 중")


def back_to(nxt: str, default: str) -> str:
    return nxt if nxt.startswith("/") and not nxt.startswith("//") else default


@router.post("/resume/build")
async def build(request: Request):
    form = await request.form()
    start_build(request)
    return RedirectResponse(back_to(str(form.get("next") or ""), "/resume"), status_code=303)


@router.post("/resume/link/{item_id}/{experience_id}")
async def resolve_link(request: Request, item_id: int, experience_id: int):
    from app.services.ledger import links
    form = await request.form()
    try:
        links.resolve(request.app.state.db, item_id, experience_id, accept=form.get("accept") == "1")
    except KeyError:
        request.app.state.flash = "연결 후보가 바뀌었어요. 다시 확인해 주세요."
    return RedirectResponse("/resume", status_code=303)


@router.post("/resume/rebuild")
async def rebuild(request: Request):
    """처음부터 다시: 모든 문단을 새로 읽는다. 경험 카드와 내가 고친 줄은 그대로."""
    from app.services import jobs as bg
    bg.start_for(request, "resume", "AI가 자료를 처음부터 다시 읽어 장부를 정리하고 있어요", resume.rebuild,
                 hint="자료 양에 따라 몇 분에서 수십 분 걸려요", short="장부 정리하는 중")
    form = await request.form()
    return RedirectResponse(back_to(str(form.get("next") or ""), "/resume"), status_code=303)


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


@router.post("/resume/item/{item_id}/star")
def star(request: Request, item_id: int):
    """⭐ 켜고 끄기. 지원서·양식 칸이 모자라면 ⭐ 줄부터 넣는다."""
    try:
        on = resume.toggle_star(request.app.state.db, item_id)
    except KeyError:
        on = False
    if request.headers.get("X-SJH-Fetch"):   # 화면이 그 자리에서 바꾼다(다시 읽지 않음)
        return JSONResponse({"star": on})
    return RedirectResponse(f"/resume#item-{item_id}", status_code=303)


@router.post("/resume/merge")
async def merge(request: Request):
    """줄 합치기: 고른 줄들을 남길 줄 하나로 모은다(빈 칸 채우고 설명은 이어 붙임, 합쳐진 줄은 숨김)."""
    form = await request.form()
    try:
        keep = int(form.get("keep") or 0)
        others = [int(x) for x in form.getlist("other") if str(x).isdigit()]
        n = resume.merge_items(request.app.state.db, keep, others)
    except (KeyError, ValueError):
        n = 0
    request.app.state.flash = (f"{n + 1}줄을 한 줄로 합쳤어요. 지원서 채울 때 모은 값을 같이 써요." if n
                               else "합칠 줄이 없어요. 같은 종류의 줄끼리만 합칠 수 있어요.")
    if form.get("from") == "twins":   # 「같은 것일 수 있는 줄」 목록을 열어 둔 채로 돌아가 다음 쌍을 이어서 고른다
        return RedirectResponse("/resume?open=twins#twins", status_code=303)
    return RedirectResponse(f"/resume#item-{keep}" if n else "/resume", status_code=303)


@router.post("/resume/not-same")
async def not_same(request: Request):
    """「다른 거예요」: 이 두 줄은 다시 묻지 않는다."""
    form = await request.form()
    try:
        resume.not_same(request.app.state.db, int(form.get("a") or 0), int(form.get("b") or 0))
    except (KeyError, ValueError):
        pass
    return RedirectResponse("/resume?open=twins#twins", status_code=303)
