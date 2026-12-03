"""T-08 설정: AI 연결(공식 CLI 설치·로그인), 경험 장부 자동 갱신."""

from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse

from app.services.josa import attach
from app.config import resource_dir
from app.db.settings import get_setting, set_setting
from app.routes.pages import NAV, nav_page, templates
from app.services.forms import store as forms_store
from app.services.forms.doc import FormError
from app.services import backup
from app.services.llm import connect, usage
from app.services.notion import export as notion
from app.services.notion import oauth

router = APIRouter()


@router.get("/settings", response_class=HTMLResponse)
def settings_page(request: Request):
    conn = request.app.state.db
    message = getattr(request.app.state, "flash", None)
    request.app.state.flash = None
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(2) as ex:   # AI 로그인 확인과 노션 페이지 목록을 같이 묻는다(따로 하면 둘을 더한 만큼 기다림)
        ai_job = ex.submit(connect.all_status)
        notion_job = ex.submit(notion_state, conn, request.app.state.paths.data_dir,
                               request.query_params.get("fresh") == "1")
        ais, nstate = ai_job.result(), notion_job.result()
    ready = [a for a in ais if a.logged_in]
    page = dict(nav_page("/settings"))
    page["headline"] = (f"AI {len(ready)}개가 연결돼 있어요" if ready else "AI를 연결해 주세요")
    return templates.TemplateResponse(request, "settings.html", {
        "nav": NAV, "page": page, "ais": ais, "message": message,
        "ledger_auto": get_setting(conn, "ledger.auto", True),
        "rebuild_calls": __import__("app.services.profile.resume", fromlist=["rebuild_calls"]).rebuild_calls(conn),
        "ledger_provider": get_setting(conn, "llm.ledger") or "",
        "notion": nstate,
        "essay_rules": get_setting(conn, "essay.rules", "") or "",
        "images": {k: bool(forms_store.image_path(conn, k)) for k in forms_store.IMAGE_KEYS},
        "usage": usage.month(conn), "budget": {k: usage.setting(conn, k) for k in usage.DEFAULTS},
        "token_choices": usage.TOKEN_CHOICES, "review_ai": get_setting(conn, "llm.review") or "",
        "collect": {k: get_setting(conn, k, d) for k, d in COLLECT_DEFAULTS.items()},
        "collect_jobs": COLLECT_JOBS, "ext_seen": get_setting(conn, "ext.last_seen") or "",
        "ext_dir": str(resource_dir() / "extension"),
        "paths": {"data": str(request.app.state.paths.data_dir), "backups": str(request.app.state.paths.backups_dir), "materials": get_setting(conn, "materials.folder") or ""},
        "last_backup": backup.last(request.app.state.paths.backups_dir),
    })


# F-21 공고 모으기 설정(수집기 F-07·F-08 이 이 값대로 돈다)
COLLECT_DEFAULTS = {"collect.jobs": ["리서치", "IB", "리스크"]}
COLLECT_JOBS = ["리서치", "IB", "리스크", "WM", "S&T", "디지털", "IT", "경영지원"]
TOGGLES = {"budget.quick_only_80", "budget.preview", "llm.reuse", "llm.light"}


def notion_state(conn, data_dir=None, fresh: bool = False) -> dict:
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
    from app.services.notion import read as nread
    st["read"] = {"pages": get_setting(conn, nread.READ_PAGES) or [], "last": get_setting(conn, nread.LAST_READ), "choices": []}
    if creds:   # 앱이 볼 수 있는 페이지: 올릴 곳 고르기·읽어 올 곳 고르기에 같이 쓴다
        try:
            shared = notion.shared_pages_cached(creds["access_token"], fresh)
        except notion.NotionError:
            shared = []
        if not parent:  # 로그인은 했는데 올릴 페이지를 아직 안 고름
            st["pages"] = shared
        picked = {p["id"].replace("-", "") for p in st["read"]["pages"]}
        chosen = picked | nread.excluded_ids(conn) | notion.under(shared, picked)
        st["read"]["choices"] = [p for p in shared if p["id"].replace("-", "") not in chosen]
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
    hint = {"claude": "브라우저에 뜬 공식 로그인 페이지에서 로그인해 주세요.",
            "gpt": "브라우저에 뜬 OpenAI 로그인 페이지에서 구독 중인 ChatGPT 계정으로 로그인해 주세요.",
            }.get(name, "창에서 「Sign in with Google」을 고르고, 브라우저에서 구독 중인 구글 계정으로 로그인해 주세요.")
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
    return _flash(request, f"{attach(IMAGE_NAME[kind], '을')} 저장했어요. 양식의 칸에 바로 들어가요.")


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
    return _flash(request, f"{attach(IMAGE_NAME[kind], '을')} 지웠어요.")


@router.get("/settings/images/{kind}")
def show_image(request: Request, kind: str):
    path = forms_store.image_path(request.app.state.db, kind) if kind in forms_store.IMAGE_KEYS else None
    if not path:
        raise HTTPException(404)
    return FileResponse(path, headers={"Cache-Control": "no-store"})


@router.post("/settings/toggle")
def toggle(request: Request, key: str = Form(...), on: str = Form("")):
    if key not in TOGGLES:
        raise HTTPException(400)
    conn = request.app.state.db
    set_setting(conn, key, on == "1")
    conn.commit()
    return RedirectResponse("/settings#" + key.split(".")[0], status_code=303)


@router.post("/settings/budget")
def budget(request: Request, monthly_calls: int = Form(300), max_tokens: int = Form(4000)):
    conn = request.app.state.db
    set_setting(conn, "budget.monthly_calls", max(0, min(monthly_calls, 100_000)))
    set_setting(conn, "budget.max_tokens", max_tokens if max_tokens in usage.TOKEN_CHOICES else 4000)
    conn.commit()
    return _flash(request, "AI 사용 한도를 저장했어요.")


@router.post("/settings/theme")
def theme(request: Request, theme: str = Form("light"), next: str = Form("")):
    from app.routes.pages import THEMES
    conn = request.app.state.db
    set_setting(conn, "ui.theme", theme if theme in THEMES else "light")
    conn.commit()
    if next.startswith("/") and not next.startswith("//"):     # 위 메뉴의 밝기 버튼: 보던 화면으로 돌아간다
        return RedirectResponse(next, status_code=303)
    return _flash(request, "어두운 화면으로 바꿨어요." if theme == "dark" else "밝은 화면으로 바꿨어요.")


@router.post("/settings/review-ai")
def review_ai(request: Request, provider: str = Form("")):
    conn = request.app.state.db
    set_setting(conn, "llm.review", provider if provider in ("claude", "gemini", "gpt") else None)
    conn.commit()
    return RedirectResponse("/settings#budget", status_code=303)


@router.post("/settings/chip")
def chip(request: Request, group: str = Form(...), value: str = Form(...)):
    allowed = {"jobs": COLLECT_JOBS}
    if group not in allowed or value not in allowed[group]:
        raise HTTPException(400)
    conn = request.app.state.db
    key = f"collect.{group}"
    cur = list(get_setting(conn, key, COLLECT_DEFAULTS[key]) or [])
    cur = [x for x in cur if x != value] if value in cur else cur + [value]
    set_setting(conn, key, [x for x in allowed[group] if x in cur])
    conn.commit()
    return RedirectResponse("/settings#collect", status_code=303)


@router.post("/settings/backup")
def make_backup(request: Request):
    paths = request.app.state.paths
    out = backup.make(request.app.state.db, paths.data_dir, paths.backups_dir)
    return _flash(request, f"백업했어요. {out} 에 저장했어요. 「백업」 옆 「열기」로 폴더를 열 수 있어요.")


@router.post("/settings/reset/{what}")
def reset_data(request: Request, what: str):
    """장부만 비우기·앱 전체 초기화. 둘 다 백업부터 하고, 취업 폴더 원본은 건드리지 않는다."""
    from app.services import reset
    paths = request.app.state.paths
    fn = {"ledger": reset.ledger, "all": reset.everything}.get(what)
    if fn is None:
        raise HTTPException(404)
    try:
        out = fn(request.app.state.db, paths.data_dir, paths.backups_dir)
    except reset.ResetError as e:
        return _flash(request, str(e))
    w = getattr(request.app.state, "watcher", None)
    if w is not None:
        w.ledger_error, w.ledger_no_ai = None, False
    if what == "ledger":
        return _flash(request, f"장부를 비웠어요. 왼쪽 아래 「장부 새로 정리」를 누르면 자료를 처음부터 다시 읽어요. 지우기 전 백업: {out.name}")
    return _flash(request, f"앱을 처음 상태로 되돌렸어요. 내 자료에서 취업 폴더부터 다시 골라 주세요. 지우기 전 백업: {out.name}")


@router.post("/settings/open/{which}")
def open_folder(request: Request, which: str):
    from pathlib import Path
    conn = request.app.state.db
    paths = request.app.state.paths
    if which == "backups":
        paths.backups_dir.mkdir(parents=True, exist_ok=True)
    target = {"data": str(paths.data_dir), "backups": str(paths.backups_dir),
              "materials": get_setting(conn, "materials.folder") or ""}.get(which)
    if not target:
        raise HTTPException(404)
    if backup.open_folder(Path(target)):
        return _flash(request, "폴더를 열었어요.")
    return _flash(request, f"폴더를 열지 못했어요. 탐색기에서 직접 열어 주세요: {target}")


@router.post("/settings/ledger")
def ledger_settings(request: Request, auto: int = Form(1), provider: str = Form("")):
    conn = request.app.state.db
    set_setting(conn, "ledger.auto", bool(auto))
    set_setting(conn, "llm.ledger", provider if provider in ("claude", "gemini", "gpt") else None)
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
        pages = notion.shared_pages_cached(data["access_token"], fresh=True)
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


# ---------------------------------------------------------------- F-31 노션에서 읽어 오기

def _notion_token(request: Request) -> str | None:
    creds = notion.load_credentials()
    return (creds or {}).get("access_token") or notion.load_token()


@router.post("/settings/notion/read/add")
def notion_read_add(request: Request, page: str = Form(""), title: str = Form(""), url: str = Form("")):
    """목록에서 고르거나 주소를 붙여 넣는다(둘 다 있으면 주소가 먼저)."""
    from app.services.notion import read as nread
    if not _notion_token(request):
        return _flash(request, "노션에 먼저 로그인해 주세요.")
    if url.strip():
        page, title = url.strip(), ""
    if not page.strip():
        return _flash(request, "목록에서 페이지를 고르거나 노션 페이지 주소를 붙여 넣어 주세요.")
    try:
        p = nread.add_page(request.app.state.db, page, title)
    except notion.NotionError as e:
        return _flash(request, str(e))
    return _flash(request, f"「{p['title'] or '고른 페이지'}」를 읽어 올 페이지에 넣었어요. 「지금 가져오기」를 누르면 하위 페이지까지 가져와요.")


@router.post("/settings/notion/read/remove")
def notion_read_remove(request: Request, page_id: str = Form(...)):
    from app.services.notion import read as nread
    nread.remove_page(request.app.state.db, page_id)
    return _flash(request, "읽어 올 페이지에서 뺐어요. 이미 가져온 파일은 취업 폴더 노션/ 에 그대로 있어요.")


@router.post("/settings/notion/read/run")
def notion_read_run(request: Request):
    from app.services import jobs
    from app.services.ingest.pipeline import has_changes, read_folder
    from app.services.notion import read as nread
    conn = request.app.state.db
    folder = get_setting(conn, "materials.folder")
    token = _notion_token(request)
    if not folder:
        return _flash(request, "먼저 「내 자료」에서 취업 폴더를 골라 주세요. 노션 글은 그 폴더의 노션/ 에 저장돼요.")
    if not token:
        return _flash(request, "노션에 먼저 로그인해 주세요.")
    watcher, refresh = request.app.state.watcher, refresher(request.app.state.paths.data_dir)

    def run(c) -> str:
        try:
            msg = nread.read_all(c, Path(folder), token)
        except notion.Unauthorized:
            new = refresh()
            if not new:
                raise
            msg = nread.read_all(c, Path(folder), new)
        if has_changes(read_folder(c, Path(folder))):
            watcher.mark_changed()
        return msg
    jobs.start_for(request, "notion-read", "노션 페이지 가져오기", run, hint="하위 페이지가 많으면 몇 분 걸려요", short="노션 가져오기")
    return RedirectResponse("/settings#notion-read", status_code=303)
