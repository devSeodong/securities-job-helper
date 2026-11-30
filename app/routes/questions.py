"""T-04 답변할 질문: 경험 카드의 빈 칸을 한 번에 하나씩 채운다."""

from __future__ import annotations

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from app.routes.pages import NAV, nav_page, templates
from app.services.questions import experience as eq

router = APIRouter()


@router.get("/questions", response_class=HTMLResponse)
def questions_page(request: Request, q: int | None = None):
    """질문 번호가 오면 그 질문 하나(자소서 빈 자리), 아니면 경험 카드별로 묶어 한눈에."""
    conn = request.app.state.db
    message = getattr(request.app.state, "flash", None)
    request.app.state.flash = None
    page = dict(nav_page("/questions"))
    if q is None:
        b = eq.board(conn)
        n = b["open"] + len(b["essay"])
        if n:
            page["headline"] = (f"경험 {len(b['cards'])}개에 채울 칸이 {b['open']}개 있어요" if b["cards"]
                                else f"자소서 초안 빈 자리 {len(b['essay'])}개에 답해 주세요")
        elif b["done"]:
            page["headline"] = "지금은 답할 질문을 모두 끝냈어요"
        else:
            page["headline"] = "아직 답할 질문이 없어요"
        return templates.TemplateResponse(request, "questions_board.html",
                                          {"nav": NAV, "page": page, "b": b, "message": message})
    v = eq.view(conn, q)
    if v["current"]:
        page["headline"] = f"답할 질문이 {v['remaining']}개 남았어요"
    elif v["done"]:
        page["headline"] = "지금은 답할 질문을 모두 끝냈어요"
    return templates.TemplateResponse(request, "questions.html", {"nav": NAV, "page": page, "v": v, "message": message})


@router.get("/questions/exp/{exp_id}", response_class=HTMLResponse)
def card_page(request: Request, exp_id: int):
    conn = request.app.state.db
    f = eq.card_form(conn, exp_id)
    if f is None:
        return RedirectResponse("/questions", status_code=303)
    message = getattr(request.app.state, "flash", None)
    request.app.state.flash = None
    page = dict(nav_page("/questions"))
    page["headline"] = (f"이 경험에 채울 칸이 {len(f['qs'])}개 있어요" if f["qs"] else "이 경험은 채울 칸이 없어요")
    order = eq.card_order(conn)
    pos = order.index(exp_id) + 1 if exp_id in order else 0
    return templates.TemplateResponse(request, "questions_card.html", {
        "nav": NAV, "page": page, "f": f, "message": message, "pos": pos, "cards": len(order)})


@router.post("/questions/exp/{exp_id}")
async def card_save(request: Request, exp_id: int):
    conn = request.app.state.db
    form = await request.form()
    answers = {int(k[2:]): str(v) for k, v in form.items() if k.startswith("a_") and k[2:].isdigit()}
    unknown = {int(k[2:]) for k in form.keys() if k.startswith("u_") and k[2:].isdigit()}
    order = eq.card_order(conn)
    filled, skipped = eq.answer_card(conn, exp_id, answers, unknown)
    if not filled and not skipped:
        request.app.state.flash = "적은 칸이 없어요. 아는 칸만 적거나 「몰라요」를 골라 주세요."
        return RedirectResponse(f"/questions/exp/{exp_id}", status_code=303)
    parts = [f"{filled}칸 채웠어요" if filled else "", f"{skipped}칸은 비워 둘게요" if skipped else ""]
    request.app.state.flash = ", ".join(p for p in parts if p) + "."
    nxt = eq.next_card(conn, order, exp_id) if form.get("go") == "next" else None
    if form.get("go") == "next" and nxt:
        return RedirectResponse(f"/questions/exp/{nxt}", status_code=303)
    return RedirectResponse("/questions" if form.get("go") == "next" else f"/questions/exp/{exp_id}", status_code=303)


@router.post("/questions/exp/{exp_id}/skip")
def card_skip(request: Request, exp_id: int):
    conn = request.app.state.db
    order = eq.card_order(conn)
    n = eq.skip_card(conn, exp_id)
    request.app.state.flash = f"이 경험의 칸 {n}개는 비워 둘게요. 다시 묻지 않아요."
    nxt = eq.next_card(conn, order, exp_id)
    return RedirectResponse(f"/questions/exp/{nxt}" if nxt else "/questions", status_code=303)


@router.post("/questions/{qid}/answer")
def answer(request: Request, qid: int, text: str = Form(""), next: str = Form("")):
    conn = request.app.state.db
    try:
        exp_id = eq.answer(conn, qid, text)
    except KeyError:
        return RedirectResponse("/questions", status_code=303)
    except ValueError:
        request.app.state.flash = "답을 적어 주세요. 모르면 「잘 모르겠어요」를 눌러도 돼요."
        return RedirectResponse(_back(next) or f"/questions?q={qid}", status_code=303)
    request.app.state.flash = "경험 카드에 채웠어요." if exp_id else "답을 저장했어요. 자소서 초안을 다시 쓸 때 써요."
    return RedirectResponse(_back(next) or _after(conn), status_code=303)


@router.post("/questions/{qid}/skip")
def skip(request: Request, qid: int, how: str = Form("later"), next: str = Form("")):
    conn = request.app.state.db
    status = "unknown" if how == "unknown" else "later"
    try:
        eq.mark(conn, qid, status)
    except KeyError:
        pass
    request.app.state.flash = ("이 칸은 비워 둘게요. 다시 묻지 않아요." if status == "unknown"
                               else "나중에 다시 물어볼게요.")
    return RedirectResponse(_back(next) or _after(conn), status_code=303)


def _back(next: str) -> str:
    """자소서 화면처럼 다른 화면에서 답했으면 그 화면으로 돌아간다(앱 안 주소만)."""
    return next if next.startswith("/") and not next.startswith("//") and "\\" not in next else ""


def _after(conn) -> str:
    """질문 하나에 답한 뒤: 자소서 빈 자리가 남았으면 다음 것, 아니면 한눈에 보기."""
    b = eq.board(conn)
    return f"/questions?q={b['essay'][0]['id']}" if b["essay"] else "/questions"
