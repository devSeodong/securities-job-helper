"""F-12·F-13 모의 심사: T-05a 실시간(SSE 로 review_events 다시 틀기), T-05b 결과."""

from __future__ import annotations

import asyncio
import json

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse, StreamingResponse

from app.routes.pages import NAV, nav_page, templates
from app.services.llm import usage
from app.services.llm.providers import LLMError
from app.services.review import panel, quick

router = APIRouter()


def _providers(request: Request):
    """테스트는 app.state.llm_providers 로 가짜 AI 를 넣는다."""
    fake = getattr(request.app.state, "llm_providers", None)
    return fake if fake is not None else panel.connected(request.app.state.db)


def _db_path(conn):
    return next(r[2] for r in conn.execute("PRAGMA database_list") if r[1] == "main")


@router.post("/postings/{pid}/essays/{qid}/panel")
def start_panel(request: Request, pid: int, qid: int, confirm: int = Form(0), size: int = Form(0),
                text: str | None = Form(None), exp: list[str] = Form([])):
    conn = request.app.state.db
    from app.db.settings import set_setting
    from app.services.postings import essays
    from app.services.review.seats import clamp
    essays.keep_typed(conn, pid, qid, text, exp)
    if size:   # 고른 심사위원 수는 다음에도 그대로
        size = clamp(size)
        set_setting(conn, panel.SIZE, size)
        conn.commit()
    size = size or panel.size_of(conn)
    providers = _providers(request)
    try:
        if not confirm and usage.setting(conn, "budget.preview"):
            pv = panel.preview(conn, pid, qid, providers, size)
            if pv:      # F-19 보내기 전에 보낼 내용과 호출 수를 먼저 보여 준다
                q = conn.execute("SELECT q.no, p.company FROM essay_questions q JOIN postings p ON p.id = q.posting_id WHERE q.id = ?",
                                 (qid,)).fetchone()
                page = dict(nav_page("/"))
                page["headline"] = f"AI를 많아야 {pv['max_calls']}번 불러요"
                return templates.TemplateResponse(request, "panel_preview.html", {
                    "nav": NAV, "page": page, "pv": pv, "pid": pid, "qid": qid, "no": q["no"], "company": q["company"]})
        r = panel.start(conn, pid, qid, providers, size)
    except (ValueError, LLMError) as e:      # 답 없음, 연결된 AI 없음, 이번 달 한도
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
        v["status"], f"{len(v['seats'])}명이 답을 읽고 있어요")
    return templates.TemplateResponse(request, "review_live.html", {"nav": NAV, "page": page, "v": v,
                                                                          "rounds": panel.ROUND_LABEL, "round_tips": panel.ROUND_TIP})


@router.get("/reviews/{rid}/events")
async def live_events(request: Request, rid: int, after: int = 0):
    conn = request.app.state.db
    last = int(request.headers.get("last-event-id") or after or 0)

    async def stream():
        nonlocal last
        idle, sent_live, sent_calls = 0, {}, None
        while True:
            evs = panel.events(conn, rid, last)
            for e in evs:
                last = e["seq"]
                data = {k: e[k] for k in ("seq", "round", "round_label", "kind", "who", "model", "model_label", "role_label",
                                          "initial", "seat", "issue_id", "issue_no", "issue_title", "raised", "text", "quote",
                                          "stance")}
                yield f"id: {last}\nevent: review\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"
            # 스트리밍: 쓰는 중인 글(바뀐 것만). id 를 달지 않아 다시 붙어도 끝난 말부터 이어진다
            live = dict(panel.LIVE.get(rid, {}))
            for slot, text in live.items():
                if sent_live.get(slot) != text:
                    yield f"event: stream\ndata: {json.dumps({'seat': slot, 'text': text}, ensure_ascii=False)}\n\n"
            sent_live = live
            st = panel.status(conn, rid)
            row = conn.execute("SELECT result_json FROM reviews WHERE id = ?", (rid,)).fetchone()
            calls = json.loads(row[0] or "{}").get("calls", 0) if row else 0
            if calls != sent_calls:
                sent_calls = calls
                yield f"event: stat\ndata: {json.dumps({'calls': calls})}\n\n"
            if st in ("done", "failed", None) and not evs:
                yield f"event: end\ndata: {json.dumps({'status': st})}\n\n"
                return
            if await request.is_disconnected():
                return
            idle = 0 if (evs or live) else idle + 1
            if idle and idle % 60 == 0:
                yield ": keep-alive\n\n"
            await asyncio.sleep(0.25)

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
def result_page(request: Request, rid: int, issue: int | None = None):
    conn = request.app.state.db
    try:
        v = panel.view(conn, rid)
    except KeyError:
        return RedirectResponse("/", status_code=303)
    page = dict(nav_page("/"))
    if v["status"] != "done":
        # 「결과만 볼게요」: 토론은 안 보고 끝나기를 기다린다
        page["headline"] = "심사가 끝나면 결과가 여기 모여요" if v["status"] != "failed" else "심사가 멈췄어요"
        return templates.TemplateResponse(request, "review_wait.html", {"nav": NAV, "page": page, "v": v})
    fixable = [i for i in v["left"] if i["suggestion_after"] and i["quote"]]
    sel = next((i for i in fixable if i["id"] == issue), fixable[0] if fixable else None)
    msg = getattr(request.app.state, "flash", None)
    request.app.state.flash = None
    return templates.TemplateResponse(request, "review_result.html",
                                      {"nav": NAV, "page": page, "v": v, "sel": sel, "message": msg})


@router.post("/reviews/{rid}/issues/{iid}/question")
def issue_question(request: Request, rid: int, iid: int):
    try:
        panel.send_question(request.app.state.db, rid, iid)
        request.app.state.flash = "「답변할 질문」에 보냈어요. 답하면 다음 초안과 검토에 들어가요."
    except KeyError:
        pass
    return RedirectResponse(f"/reviews/{rid}#issue-{iid}", status_code=303)


@router.post("/reviews/{rid}/issues/{iid}/answer")
def issue_answer(request: Request, rid: int, iid: int, text: str = Form("")):
    """「알려 주고 고치기」: 답을 장부에 넣고 그 사실로 고친 문장을 받는다."""
    conn = request.app.state.db
    try:
        ok = panel.answer_issue(conn, rid, iid, text, _providers(request))
        quoted = conn.execute("SELECT quote FROM review_issues WHERE id = ?", (iid,)).fetchone()
        request.app.state.flash = ("알려 준 내용으로 고친 문장을 만들었어요. 보고 넣어 주세요." if ok
                                   else "알려 준 내용은 경험에 넣었어요. 고치려면 조금 더 알려 주세요." if quoted and quoted[0]
                                   else "알려 준 내용은 경험에 넣었어요. 다음 초안과 검토에 써요.")
    except (KeyError, StopIteration):
        pass
    except (ValueError, LLMError) as e:
        request.app.state.flash = str(e)
    return RedirectResponse(f"/reviews/{rid}#issue-{iid}", status_code=303)


@router.post("/reviews/{rid}/issues/{iid}/refix")
def issue_refix(request: Request, rid: int, iid: int):
    """반박이 엇갈려 고친 문장이 없는 지적: 그래도 고친 문장을 받아 본다."""
    conn = request.app.state.db
    try:
        ok = panel.refix(conn, rid, iid, _providers(request))
        request.app.state.flash = None if ok else "고치려면 알려 줄 내용이 더 필요해요."
    except (KeyError, StopIteration):
        pass
    except (ValueError, LLMError) as e:
        request.app.state.flash = str(e)
    return RedirectResponse(f"/reviews/{rid}#issue-{iid}", status_code=303)


@router.post("/reviews/{rid}/issues/{iid}/unknown")
def issue_unknown(request: Request, rid: int, iid: int):
    try:
        panel.unknown_issue(request.app.state.db, rid, iid)
    except KeyError:
        pass
    return RedirectResponse(f"/reviews/{rid}", status_code=303)


@router.post("/reviews/{rid}/issues/{iid}/dismiss")
def issue_dismiss(request: Request, rid: int, iid: int):
    panel.dismiss(request.app.state.db, rid, iid)
    return RedirectResponse(f"/reviews/{rid}", status_code=303)


@router.post("/reviews/{rid}/issues/{iid}/apply")
def apply_fix(request: Request, rid: int, iid: int, text: str = Form("")):
    conn = request.app.state.db
    try:
        v = panel.view(conn, rid)
        ver = quick.apply_fix(conn, v["pid"], v["qid"], iid, text)
        request.app.state.flash = f"고친 문장을 넣어 {ver}번째 버전으로 저장했어요."
    except KeyError:
        pass
    except ValueError as e:
        request.app.state.flash = str(e)
    return RedirectResponse(f"/reviews/{rid}", status_code=303)
