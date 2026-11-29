"""T-08 설정: AI 연결(공식 CLI 설치·로그인), 경험 장부 자동 갱신."""

from __future__ import annotations

from fastapi import APIRouter, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse

from app.db.settings import get_setting, set_setting
from app.routes.pages import NAV, nav_page, templates
from app.services.forms import store as forms_store
from app.services.forms.doc import FormError
from app.services.llm import connect
from app.services.notion import export as notion
from app.services.notion import oauth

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
        "notion": notion_state(conn, request.app.state.paths.data_dir),
        "essay_rules": get_setting(conn, "essay.rules", "") or "",
        "images": {k: bool(forms_store.image_path(conn, k)) for k in forms_store.IMAGE_KEYS},
    })


def notion_state(conn, data_dir=None) -> dict:
    creds = notion.load_credentials()
    parent = get_setting(conn, "notion.parent_id")
    st = {
        "connected": bool(parent) and bool(creds),
        "logged_in": bool(creds),
        "workspace": (creds or {}).get("workspace_name") or "",
        "oauth_ready": oauth.load_app(data_dir) is not None,
        "parent_url": get_setting(conn, "notion.parent_url") or "",
        "parent_title": get_setting(conn, "notion.parent_title") or "",
        "page_url": get_setting(conn, "notion.page_url"),
        "last_export": get_setting(conn, "notion.last_export"),
        "pages": [],
    }
    if creds and not parent:  # 로그인은 했는데 올릴 페이지를 아직 안 고름
        try:
            st["pages"] = notion.shared_pages(creds["access_token"])
        except notion.NotionError:
            pass
    return st


def refresher(data_dir):
    """OAuth 토큰이 만료됐을 때 새로 받아 저장하고 돌려준다."""
    def run() -> str | None:
        creds, app = notion.load_credentials(), oauth.load_app(data_dir)
        if not creds or creds.get("kind") != "oauth" or not creds.get("refresh_token") or not app:
            return None
        try:
            data = oauth.refresh(app, creds["refresh_token"])
            notion.save_credentials(creds | {"access_token": data["access_token"],
                                             "refresh_token": data.get("refresh_token") or creds["refresh_token"]})
        except (notion.NotionError, KeyError):
            return None
        return data["access_token"]
    return run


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


@router.post("/settings/essay-rules")
def essay_rules(request: Request, rules: str = Form("")):
    set_setting(request.app.state.db, "essay.rules", rules.strip() or None)
    request.app.state.db.commit()
    return _flash(request, "자소서 규칙을 저장했어요. 다음 AI 초안과 검토부터 지켜요.")


IMAGE_NAME = {"photo": "증명사진", "sign": "서명 이미지"}


@router.post("/settings/images/{kind}")
async def upload_image(request: Request, kind: str, file: UploadFile = File(...)):
    if kind not in forms_store.IMAGE_KEYS:
        raise HTTPException(404)
    data = await file.read(5 * 1024 * 1024 + 1)
    if len(data) > 5 * 1024 * 1024:
        return _flash(request, "5MB보다 작은 이미지를 올려 주세요.")
    try:
        forms_store.save_image(request.app.state.db, request.app.state.paths.data_dir, kind, file.filename or "", data)
    except FormError as e:
        return _flash(request, str(e))
    return _flash(request, f"{IMAGE_NAME[kind]}을 저장했어요. 양식의 칸에 바로 들어가요.")


@router.post("/settings/images/{kind}/delete")
def delete_image(request: Request, kind: str):
    if kind not in forms_store.IMAGE_KEYS:
        raise HTTPException(404)
    conn = request.app.state.db
    path = forms_store.image_path(conn, kind)
    if path:
        path.unlink(missing_ok=True)
    set_setting(conn, forms_store.IMAGE_KEYS[kind], None)
    conn.commit()
    return _flash(request, f"{IMAGE_NAME[kind]}을 지웠어요.")


@router.get("/settings/images/{kind}")
def show_image(request: Request, kind: str):
    path = forms_store.image_path(request.app.state.db, kind) if kind in forms_store.IMAGE_KEYS else None
    if not path:
        raise HTTPException(404)
    return FileResponse(path, headers={"Cache-Control": "no-store"})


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
        set_setting(conn, "notion.parent_title", None)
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
    set_setting(request.app.state.db, "notion.parent_title", None)
    return _flash(request, "노션 연결을 끊었어요. 이미 올린 페이지는 노션에 그대로 있어요.")


def _redirect_uri(request: Request) -> str:
    # 노션은 리디렉션 주소에 IP(127.0.0.1)를 받지 않는다. 같은 PC를 가리키는 localhost 로 바꿔 보낸다.
    return oauth.redirect_uri(str(request.base_url))


@router.get("/settings/notion/login")
def notion_login(request: Request):
    app = oauth.load_app(request.app.state.paths.data_dir)
    if app is None:
        return _flash(request, "노션 버튼 로그인이 아직 준비되지 않았어요. 앱을 만든 사람이 노션 공개 통합을 등록해야 해요. "
                               "그 전까지는 아래 「직접 넣기」로 연결할 수 있어요.")
    from app.main import PREFERRED_PORT
    if request.url.hostname in ("127.0.0.1", "localhost") and request.url.port != PREFERRED_PORT:
        return _flash(request, f"다른 프로그램이 {PREFERRED_PORT} 포트를 쓰고 있어서 노션 버튼 로그인을 할 수 없어요. "
                               "그 프로그램을 끄고 앱을 다시 켜거나, 아래 「직접 넣기」로 연결해 주세요.")
    state = oauth.new_state()
    request.app.state.notion_oauth_state = state
    return RedirectResponse(oauth.authorize_url(app, _redirect_uri(request), state), status_code=303)


@router.get("/settings/notion/callback")
def notion_callback(request: Request, code: str = "", state: str = "", error: str = ""):
    expected = getattr(request.app.state, "notion_oauth_state", None)
    request.app.state.notion_oauth_state = None
    if error:
        return _flash(request, "노션 로그인을 취소했어요." if error == "access_denied" else f"노션 로그인을 마치지 못했어요. ({error})")
    if not code or not expected or state != expected:
        return _flash(request, "노션 로그인 확인이 맞지 않아요. 「노션으로 로그인」을 다시 눌러 주세요.")
    app = oauth.load_app(request.app.state.paths.data_dir)
    conn = request.app.state.db
    try:
        data = oauth.exchange_code(app, code, _redirect_uri(request))
        notion.save_credentials({"kind": "oauth", "access_token": data["access_token"],
                                 "refresh_token": data.get("refresh_token"),
                                 "workspace_name": data.get("workspace_name")})
        pages = notion.shared_pages(data["access_token"])
    except notion.NotionError as e:
        return _flash(request, str(e))
    if len(pages) == 1:
        _set_parent(conn, pages[0])
        return _flash(request, f"노션에 로그인했어요. 「{pages[0]['title']}」 페이지 아래에 경험 장부를 올릴게요.")
    set_setting(conn, "notion.parent_id", None)
    if not pages:
        return _flash(request, "노션에 로그인했는데 허용한 페이지가 없어요. 「노션으로 로그인」을 다시 눌러 올릴 페이지를 골라 주세요.")
    return _flash(request, "노션에 로그인했어요. 경험 장부를 올릴 페이지를 골라 주세요.")


def _set_parent(conn, page: dict) -> None:
    if get_setting(conn, "notion.parent_id") != page["id"]:
        set_setting(conn, "notion.page_id", None)
        set_setting(conn, "notion.page_url", None)
    set_setting(conn, "notion.parent_id", page["id"])
    set_setting(conn, "notion.parent_url", page.get("url") or "")
    set_setting(conn, "notion.parent_title", page.get("title") or "")


@router.post("/settings/notion/parent")
def notion_parent(request: Request, page_id: str = Form(...)):
    token = notion.load_token()
    if not token:
        return _flash(request, "노션에 먼저 로그인해 주세요.")
    try:
        page = next((p for p in notion.shared_pages(token) if p["id"] == page_id), None)
    except notion.NotionError as e:
        return _flash(request, str(e))
    if page is None:
        return _flash(request, "그 페이지를 찾지 못했어요. 다시 골라 주세요.")
    _set_parent(request.app.state.db, page)
    return _flash(request, f"「{page['title']}」 페이지 아래에 경험 장부를 올릴게요.")
