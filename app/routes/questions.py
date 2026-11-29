"""T-04 답변할 질문: 경험 카드의 빈 칸을 한 번에 하나씩 채운다."""

from __future__ import annotations

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from app.routes.pages import NAV, nav_page, templates
from app.services.questions import experience as eq

router = APIRouter()


@router.get("/questions", response_class=HTMLResponse)
def questions_page(request: Request, q: int | None = None):
    conn = request.app.state.db
    v = eq.view(conn, q)
    message = getattr(request.app.state, "flash", None)
    request.app.state.flash = None
    page = dict(nav_page("/questions"))
    if v["current"]:
        page["headline"] = f"답할 질문이 {v['remaining']}개 남았어요"
    elif v["done"]:
        page["headline"] = "지금은 답할 질문을 모두 끝냈어요"
    else:
        page["headline"] = "아직 답할 질문이 없어요"
    return templates.TemplateResponse(request, "questions.html", {"nav": NAV, "page": page, "v": v, "message": message})


@router.post("/questions/{qid}/answer")
def answer(request: Request, qid: int, text: str = Form("")):
    conn = request.app.state.db
    try:
        exp_id = eq.answer(conn, qid, text)
    except KeyError:
        return RedirectResponse("/questions", status_code=303)
    except ValueError:
        request.app.state.flash = "답을 적어 주세요. 모르면 「잘 모르겠어요」를 눌러도 돼요."
        return RedirectResponse(f"/questions?q={qid}", status_code=303)
    request.app.state.flash = "경험 카드에 채웠어요." if exp_id else "답을 저장했어요. 자소서 초안을 다시 쓸 때 써요."
    return RedirectResponse("/questions", status_code=303)


@router.post("/questions/{qid}/skip")
def skip(request: Request, qid: int, how: str = Form("later")):
    conn = request.app.state.db
    status = "unknown" if how == "unknown" else "later"
    try:
        eq.mark(conn, qid, status)
    except KeyError:
        pass
    request.app.state.flash = ("이 칸은 비워 둘게요. 다시 묻지 않아요." if status == "unknown"
                               else "나중에 다시 물어볼게요.")
    return RedirectResponse("/questions", status_code=303)
