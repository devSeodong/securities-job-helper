"""T-08 설정: AI 연결(공식 CLI 설치·로그인), 경험 장부 자동 갱신."""

from __future__ import annotations

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from app.db.settings import get_setting, set_setting
from app.routes.pages import NAV, nav_page, templates
from app.services.llm import connect
from app.services.notion import export as notion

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
        "notion": notion_state(conn),
    })


def notion_state(conn) -> dict:
    return {
        "connected": bool(get_setting(conn, "notion.parent_id")) and bool(notion.load_token()),
        "parent_url": get_setting(conn, "notion.parent_url") or "",
        "page_url": get_setting(conn, "notion.page_url"),
        "last_export": get_setting(conn, "notion.last_export"),
    }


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


@router.post("/settings/notion")
def notion_connect(request: Request, token: str = Form(""), parent: str = Form("")):
    conn = request.app.state.db
    token = token.strip()
    parent_id = notion.page_id_from(parent)
    if not parent_id:
        return _flash(request, "노션 페이지 주소를 알아보지 못했어요. 페이지에서 「링크 복사」한 주소를 붙여 넣어 주세요.")
    token = token or notion.load_token() or ""
    if not token:
        return _flash(request, "노션 통합 토큰을 넣어 주세요.")
    try:
        notion.check(token, parent_id)
        notion.save_token(token)
    except notion.NotionError as e:
        return _flash(request, str(e))
    if get_setting(conn, "notion.parent_id") != parent_id:
        set_setting(conn, "notion.page_id", None)  # 부모가 바뀌면 새 페이지를 만든다
        set_setting(conn, "notion.page_url", None)
    set_setting(conn, "notion.parent_id", parent_id)
    set_setting(conn, "notion.parent_url", parent.strip())
    return _flash(request, "노션을 연결했어요. 자료 화면에서 「노션으로 내보내기」를 누르면 경험 장부가 올라가요.")


@router.post("/settings/notion/disconnect")
def notion_disconnect(request: Request):
    notion.delete_token()
    set_setting(request.app.state.db, "notion.parent_id", None)
    return _flash(request, "노션 연결을 끊었어요. 이미 올린 페이지는 노션에 그대로 있어요.")
