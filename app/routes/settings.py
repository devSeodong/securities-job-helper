"""T-08 설정: AI 연결(공식 CLI 설치·로그인), 경험 장부 자동 갱신."""

from __future__ import annotations

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from app.db.settings import get_setting, set_setting
from app.routes.pages import NAV, nav_page, templates
from app.services.llm import connect

router = APIRouter()


@router.get("/settings", response_class=HTMLResponse)
def settings_page(request: Request):
    conn = request.app.state.db
    message = getattr(request.app.state, "flash", None)
    request.app.state.flash = None
    ais = connect.all_status()
    ready = [a for a in ais if a.logged_in]
    page = dict(nav_page("/settings"))
    page["headline"] = (f"AI {len(ready)}개가 연결돼 있어요" if ready else "AI를 연결해 주세요")
    return templates.TemplateResponse(request, "settings.html", {
        "nav": NAV, "page": page, "ais": ais, "message": message,
        "ledger_auto": get_setting(conn, "ledger.auto", True),
        "ledger_provider": get_setting(conn, "llm.ledger") or "",
    })


def _flash(request: Request, text: str) -> RedirectResponse:
    request.app.state.flash = text
    return RedirectResponse("/settings", status_code=303)


@router.post("/settings/ai/{name}/install")
def install(request: Request, name: str):
    if name not in connect.INSTALL:
        return _flash(request, "알 수 없는 AI예요.")
    try:
        connect.open_install(name)
    except RuntimeError as e:
        return _flash(request, str(e))
    return _flash(request, f"{connect.LABEL[name]} 설치 창을 열었어요. 창에서 설치가 끝나면 이 화면을 새로고침해 주세요.")


@router.post("/settings/ai/{name}/login")
def login(request: Request, name: str):
    if name not in connect.LOGIN:
        return _flash(request, "알 수 없는 AI예요.")
    try:
        connect.open_login(name)
    except RuntimeError as e:
        return _flash(request, str(e))
    hint = ("브라우저에 뜬 공식 로그인 페이지에서 로그인해 주세요." if name == "claude"
            else "창에서 「Sign in with Google」을 고르고, 브라우저에서 구독 중인 구글 계정으로 로그인해 주세요.")
    return _flash(request, f"{connect.LABEL[name]} 로그인 창을 열었어요. {hint} 끝나면 이 화면을 새로고침해 주세요.")


@router.post("/settings/ledger")
def ledger_settings(request: Request, auto: int = Form(1), provider: str = Form("")):
    conn = request.app.state.db
    set_setting(conn, "ledger.auto", bool(auto))
    set_setting(conn, "llm.ledger", provider if provider in ("claude", "gemini") else None)
    conn.commit()
    return _flash(request, "경험 장부 설정을 저장했어요.")
