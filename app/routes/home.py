"""한눈에(대시보드, T-00). 앱을 켜면 처음 보는 화면. AI 호출 없음."""

from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse

from app.routes.pages import NAV, ledger_state, nav_page, templates
from app.services import dashboard

router = APIRouter()


@router.get("/home", response_class=HTMLResponse)
def home_page(request: Request):
    conn = request.app.state.db
    d = dashboard.summary(conn, ledger=ledger_state(request))
    page = dict(nav_page("/home"))
    if d["empty"]:
        page["headline"] = "취업 폴더부터 연결해 볼까요"
    elif d["todo"]:
        page["headline"] = f"지금 할 일이 {len(d['todo'])}가지 있어요"
    else:
        page["headline"] = "지금 급한 일은 없어요"
    flash, request.app.state.flash = getattr(request.app.state, "flash", None), None
    return templates.TemplateResponse(request, "home.html", {"nav": NAV, "page": page, "d": d, "message": flash})
