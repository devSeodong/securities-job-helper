"""F-12·F-13 15인 모의 심사: T-05a 실시간(SSE 로 review_events 다시 틀기), T-05b 결과."""

from __future__ import annotations

import asyncio
import json

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, RedirectResponse, StreamingResponse

from app.routes.pages import NAV, nav_page, templates
from app.services.review import panel, quick

router = APIRouter()


def _providers(request: Request):
    """테스트는 app.state.llm_providers 로 가짜 AI 를 넣는다."""
    fake = getattr(request.app.state, "llm_providers", None)
    return fake if fake is not None else panel.connected(request.app.state.db)


def _db_path(conn):
    return next(r[2] for r in conn.execute("PRAGMA database_list") if r[1] == "main")


@router.post("/postings/{pid}/essays/{qid}/panel")
def start_panel(request: Request, pid: int, qid: int):
    conn = request.app.state.db
    providers = _providers(request)
    try:
        r = panel.start(conn, pid, qid, providers)
    except ValueError as e:      # 답 없음, 연결된 AI 없음
        request.app.state.flash = str(e)
        return RedirectResponse(f"/postings/{pid}/essays/{qid}", status_code=303)
    if r["new"]:
        panel.start_background(_db_path(conn), r["id"], providers)
    elif panel.status(conn, r["id"]) == "done":
        request.app.state.flash = "글이 그대로라 지난 심사를 보여 드려요."
        return RedirectResponse(f"/reviews/{r['id']}", status_code=303)
    return RedirectResponse(f"/reviews/{r['id']}/live", status_code=303)


@router.get("/reviews/{rid}/live", response_class=HTMLResponse)
def live_page(request: Request, rid: int):
    try:
        v = panel.view(request.app.state.db, rid)
    except KeyError:
        return RedirectResponse("/", status_code=303)
    page = dict(nav_page("/"))
    page["headline"] = {"done": "심사를 마쳤어요", "failed": "심사가 멈췄어요", "paused": "심사를 잠시 멈췄어요"}.get(
        v["status"], "15명이 답을 읽고 있어요")
    return templates.TemplateResponse(request, "review_live.html", {"nav": NAV, "page": page, "v": v})


@router.get("/reviews/{rid}/events")
async def live_events(request: Request, rid: int, after: int = 0):
    conn = request.app.state.db
    last = int(request.headers.get("last-event-id") or after or 0)

    async def stream():
        nonlocal last
        idle = 0
        while True:
            evs = panel.events(conn, rid, last)
            for e in evs:
                last = e["seq"]
                data = {k: e[k] for k in ("seq", "round", "round_label", "kind", "who", "model", "model_label", "seat",
                                          "issue_id", "text", "quote", "stance")}
                yield f"id: {last}\nevent: review\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"
            st = panel.status(conn, rid)
            if st in ("done", "failed", None) and not evs:
                yield f"event: end\ndata: {json.dumps({'status': st})}\n\n"
                return
            if await request.is_disconnected():
                return
            idle = 0 if evs else idle + 1
            if idle and idle % 30 == 0:
                yield ": keep-alive\n\n"
            await asyncio.sleep(0.5)

    return StreamingResponse(stream(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@router.post("/reviews/{rid}/pause")
def pause(request: Request, rid: int):
    panel.set_paused(request.app.state.db, rid, True)
    return RedirectResponse(f"/reviews/{rid}/live", status_code=303)


@router.post("/reviews/{rid}/resume")
def resume(request: Request, rid: int):
    panel.set_paused(request.app.state.db, rid, False)
    return RedirectResponse(f"/reviews/{rid}/live", status_code=303)


@router.get("/reviews/{rid}", response_class=HTMLResponse)
def result_page(request: Request, rid: int):
    conn = request.app.state.db
    try:
        v = panel.view(conn, rid)
    except KeyError:
        return RedirectResponse("/", status_code=303)
    if v["status"] != "done":
        return RedirectResponse(f"/reviews/{rid}/live", status_code=303)
    page = dict(nav_page("/"))
    n = len(v["left"])
    page["headline"] = f"고칠 곳 {n}곳이 남았어요" if n else "15명 모두 고칠 곳을 찾지 못했어요"
    msg = getattr(request.app.state, "flash", None)
    request.app.state.flash = None
    return templates.TemplateResponse(request, "review_result.html", {"nav": NAV, "page": page, "v": v, "message": msg})


@router.post("/reviews/{rid}/issues/{iid}/apply")
def apply_fix(request: Request, rid: int, iid: int):
    conn = request.app.state.db
    try:
        v = panel.view(conn, rid)
        ver = quick.apply_fix(conn, v["pid"], v["qid"], iid)
        request.app.state.flash = f"고친 문장을 넣어 {ver}번째 버전으로 저장했어요."
    except KeyError:
        pass
    except ValueError as e:
        request.app.state.flash = str(e)
    return RedirectResponse(f"/reviews/{rid}", status_code=303)
