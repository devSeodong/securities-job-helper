"""F-16·F-23 웹 지원서 (T-06 웹): 앱 전용 크롬 창 → 화면 칸 읽기 → 내 자료로 채우기. 제출은 동생이."""

from __future__ import annotations

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from app.db.settings import get_setting, set_setting
from app.routes.pages import NAV, nav_page, templates
from app.services.apply import browser, web
from app.services.forms import mapping
from app.services.postings import store

router = APIRouter()


def _why(msg: str, e: Exception) -> str:
    """도구가 없을 때처럼 그대로 보여 줄 문장이면 그것만, 아니면 앞 문장 + 원인 조금."""
    if isinstance(e, browser.BrowserError):
        return str(e)
    return f"{msg} ({str(e)[:80]})"


def _flash(request: Request):
    m = getattr(request.app.state, "flash", None)
    request.app.state.flash = None
    return m


def _say(request: Request, pid: int, msg: str) -> RedirectResponse:
    request.app.state.flash = msg
    return RedirectResponse(f"/postings/{pid}/apply", status_code=303)


def _session(request: Request) -> browser.Session:
    return browser.session(request.app.state.paths.data_dir)


@router.get("/postings/{pid}/apply", response_class=HTMLResponse)
def apply_page(request: Request, pid: int):
    conn = request.app.state.db
    p = store.detail(conn, pid)
    if p is None:
        return RedirectResponse("/", status_code=303)
    scan = web.SCANS.get(pid)
    url = get_setting(conn, f"apply.url.{pid}") or ""
    page = dict(nav_page("/"))
    entry = web.entry_steps(scan["rows"]) if scan else None
    if entry:
        page["headline"] = "지원서를 시작하는 화면이에요"
    elif scan:
        c = web.summary(scan["rows"])
        page["headline"] = f"칸 {len(scan['rows'])}개 중 {c['ready']}개를 내 자료로 채울 수 있어요"
    else:
        page["headline"] = "지원서 화면을 열고 칸을 읽어 올게요"
    return templates.TemplateResponse(request, "apply.html", {
        "nav": NAV, "page": page, "p": p, "scan": scan, "url": url, "message": _flash(request),
        "summary": web.summary(scan["rows"]) if scan else None, "open": _session(request).is_open(), "entry": entry,
        "catalog": mapping.catalog(conn, pid)})


@router.post("/postings/{pid}/apply/open")
def open_site(request: Request, pid: int, url: str = Form("")):
    conn = request.app.state.db
    url = url.strip()
    if url and not url.startswith(("http://", "https://", "file://")):
        url = "https://" + url
    if url:
        set_setting(conn, f"apply.url.{pid}", url)

    def go(ctx):
        page = ctx.pages[-1] if ctx.pages else ctx.new_page()
        if url:
            page.goto(url, wait_until="domcontentloaded", timeout=30000)
        page.bring_to_front()
        return page.url

    try:
        _session(request).call(go)
    except Exception as e:
        return _say(request, pid, _why("지원서 창을 열지 못했어요. 크롬이 깔려 있는지 확인해 주세요.", e))
    return _say(request, pid, "지원서 창을 열었어요. 로그인하고 지원서 쓰는 화면까지 간 뒤 「이 화면 칸 읽기」를 눌러 주세요.")


def _scan(request: Request) -> tuple[str, list[web.WebField]]:
    def read(ctx):
        page = browser.current_page(ctx)
        return page.url, web.scan_page(page)
    return _session(request).call(read)


@router.post("/postings/{pid}/apply/scan")
def scan(request: Request, pid: int):
    conn = request.app.state.db
    if not _session(request).is_open():
        return _say(request, pid, "먼저 「지원서 창 열기」를 눌러 주세요.")
    try:
        url, fields = _scan(request)
    except Exception as e:
        return _say(request, pid, _why("화면을 읽지 못했어요. 창이 닫혔으면 다시 열어 주세요.", e))
    if not fields:
        return _say(request, pid, "이 화면에서 입력 칸을 찾지 못했어요. 지원서 쓰는 화면으로 가서 다시 눌러 주세요.")
    rows = web.plan(conn, pid, fields)
    web.store_scan(pid, url, fields, rows)
    c = web.summary(rows)
    if web.entry_steps(rows):
        return _say(request, pid, "지원서 시작 화면이에요. 이름·연락처는 「창에 채우기」로 넣고, 동의 체크와 비밀번호는 창에서 직접 해 주세요.")
    return _say(request, pid, f"칸 {len(rows)}개를 읽었어요. {c['ready']}개는 바로 채울 수 있고, {c['ask']}개는 적어 주셔야 해요.")


@router.post("/postings/{pid}/apply/fill")
async def fill(request: Request, pid: int):
    conn = request.app.state.db
    sc = web.SCANS.get(pid)
    if not sc:
        return _say(request, pid, "먼저 「이 화면 칸 읽기」를 눌러 주세요.")
    form = await request.form()
    keys = {k[2:]: str(v) for k, v in form.items() if k.startswith("k_")}
    typed = {k[2:]: str(v).strip() for k, v in form.items() if k.startswith("v_")}
    prof = mapping._profile(conn)
    items = []
    for r in sc["rows"]:
        f = r["f"]
        sjh = f["sjh"]
        if r["status"] in ("skip", "filled"):
            continue
        if sjh in keys and keys[sjh] != (r["key"] or ""):          # 동생이 항목을 바꿈
            r["key"] = keys[sjh] or None
            v = web.value_of(conn, r["key"], prof) if r["key"] else None
            r["value"], r["status"] = (v, "ready") if v else ("", "ask")
        if typed.get(sjh):
            r["value"], r["status"] = typed[sjh], "ready"
            if f["kind"] != "essay":
                web.remember(conn, f["label"], typed[sjh])
        if r["status"] == "ready" and r["value"]:
            wf = web.WebField(**f)
            items.append({"sjh": sjh, "value": web._fit(wf, r["value"])})
    if not items:
        return _say(request, pid, "채울 값이 없어요. 내 자료에 없는 칸은 적어 주세요.")
    try:
        res = _session(request).call(lambda ctx: web.fill_page(browser.current_page(ctx), items))
    except Exception as e:
        return _say(request, pid, _why("창에 넣지 못했어요. 창이 닫혔으면 다시 열고 칸을 읽어 주세요.", e))
    ok = sum(1 for v in res.values() if v == "ok")
    for r in sc["rows"]:
        if (st := res.get(r["f"]["sjh"])) and r["status"] == "ready":
            r["result"] = st
    missed = len(items) - ok
    if _status(conn, pid) in ("new", "interest"):
        store.set_status(conn, pid, "writing")
    msg = f"{ok}칸을 넣었어요."
    if missed:
        msg += f" {missed}칸은 넣지 못했어요(선택지가 맞지 않거나 화면이 바뀜). 창에서 직접 확인해 주세요."
    msg += " 내용을 확인한 뒤 제출은 직접 눌러 주세요."
    return _say(request, pid, msg)


def _status(conn, pid: int) -> str:
    row = conn.execute("SELECT status FROM postings WHERE id = ?", (pid,)).fetchone()
    return row[0] if row else ""


@router.post("/postings/{pid}/apply/essays")
def essays(request: Request, pid: int):
    conn = request.app.state.db
    if not _session(request).is_open():
        return _say(request, pid, "먼저 「지원서 창 열기」를 눌러 주세요.")
    try:
        _, fields = _scan(request)
    except Exception as e:
        return _say(request, pid, _why("화면을 읽지 못했어요.", e))
    n = web.import_essays(conn, pid, fields)
    if not n:
        return _say(request, pid, "이 화면에서 새 자소서 문항을 찾지 못했어요. 문항이 보이는 화면에서 다시 눌러 주세요.")
    request.app.state.flash = f"자소서 문항 {n}개를 가져왔어요."
    return RedirectResponse(f"/postings/{pid}", status_code=303)


# ---------------------------------------------------------------- F-07 보고 있는 공고 저장
# 공고 모음 사이트(링커리어 약관 제16조·제39조 등)는 프로그램으로 모으는 걸 막는다. 그래서 앱이 돌아다니며
# 모으지 않고, 동생이 앱 전용 창에서 연 공고 한 건을 동생이 누를 때만 저장한다.
START = "collect.start_url"


@router.post("/postings/browser/open")
def open_finder(request: Request):
    conn = request.app.state.db
    start = get_setting(conn, START) or "https://linkareer.com/list/recruit"

    def go(ctx):
        page = ctx.pages[-1] if ctx.pages else ctx.new_page()
        if page.url in ("about:blank", "chrome://newtab/", ""):
            page.goto(start, wait_until="domcontentloaded", timeout=30000)
        page.bring_to_front()
        return page.url

    try:
        _session(request).call(go)
    except Exception as e:
        request.app.state.flash = _why("창을 열지 못했어요. 크롬이 깔려 있는지 확인해 주세요.", e)
        return RedirectResponse("/", status_code=303)
    request.app.state.flash = "창을 열었어요. 공고를 연 다음 「지금 화면을 공고로 저장」을 눌러 주세요."
    return RedirectResponse("/", status_code=303)


READ_TEXT = "() => [document.title || '', document.body ? document.body.innerText : '']"


def read_current(ctx) -> tuple[str, str, str]:
    """(주소, 제목, 본문). 공고 본문이 iframe 안에 있는 사이트가 많아 프레임 글도 모은다."""
    page = browser.current_page(ctx)
    title, text = "", ""
    for i, fr in enumerate(page.frames):
        try:
            t, body = fr.evaluate(READ_TEXT)
        except Exception:
            continue
        if i == 0:
            title = t
        if body and body.strip() and body.strip() not in text:
            text += ("\n\n" if text else "") + body.strip()
    return page.url, title, text


@router.post("/postings/from-browser")
def save_current(request: Request):
    from app.services.postings.fetch import FetchError
    from app.services.postings.store import MIN_PASTE
    conn = request.app.state.db
    if not _session(request).is_open():
        request.app.state.flash = "먼저 「공고 찾는 창 열기」를 눌러 공고를 열어 주세요."
        return RedirectResponse("/", status_code=303)
    try:
        url, title, text = _session(request).call(read_current)
    except Exception as e:
        request.app.state.flash = _why("화면을 읽지 못했어요. 창이 닫혔으면 다시 열어 주세요.", e)
        return RedirectResponse("/", status_code=303)
    if not url.startswith(("http://", "https://")):
        request.app.state.flash = "공고 화면이 아니에요. 공고를 연 다음 다시 눌러 주세요."
        return RedirectResponse("/", status_code=303)
    try:
        if len(text.strip()) >= MIN_PASTE:
            pid, msg = store.add_posting(conn, url=url, text=f"{title}\n{text}" if title else text)
        else:   # 글이 거의 없으면(이미지 공고) 주소로 읽어 글자 인식
            from app.routes.postings import _ocr
            pid, msg = store.add_posting(conn, url=url, ocr=_ocr(conn))
    except FetchError as e:
        request.app.state.flash = str(e)
        return RedirectResponse("/", status_code=303)
    request.app.state.flash = msg
    return RedirectResponse(f"/postings/{pid}", status_code=303)
