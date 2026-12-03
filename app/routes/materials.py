"""T-01 내 자료: 취업 폴더 연결, 다시 읽기, 읽은 결과 보기."""

from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, File, Form, Request, UploadFile
from starlette.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse

from app.db.settings import get_setting, set_setting
from app.routes.pages import NAV, nav_page, templates
from app.services.ingest.pipeline import (
    file_detail,
    has_changes,
    materials_overview,
    read_folder,
    set_chunk_excluded,
    set_send_raw,
    warning_files,
)
from app.services.ingest import inbox
from app.services.ingest.inbox import InboxError, save_image, save_memo
from app.services.ledger.update import ledger_view
from app.services.questions.experience import open_count as _open_count, sync as _sync_questions
from app.services.profile import store as profile_store

router = APIRouter()
FOLDER_KEY = "materials.folder"


# 기본 정보 중 화면에서도 가려 두는 항목 (눌러야 보여요)
PRIVATE_KEYS = {"phone", "email", "address", "birth", "rrn"}
KIND_LABEL = {"pdf": "PDF", "docx": "워드", "hwpx": "한글", "hwp": "한글", "image": "사진", "etc": "문서"}
STATUS_ORDER = {"ocr_check": 0, "error": 0, "new": 1, "read": 2}


def _decorate_files(files: list[dict], folder: str | None) -> list[dict]:
    by_id = {f["id"]: f for f in files}
    root = Path(folder) if folder else None
    for f in files:
        suffix = f["name"].rsplit(".", 1)[-1].lower() if "." in f["name"] else ""
        f["kind_label"] = {"xlsx": "엑셀", "pptx": "PPT", "txt": "메모", "md": "메모"}.get(suffix, KIND_LABEL.get(f["kind"], "문서"))
        f["title"] = f["name"].rsplit(".", 1)[0] if "." in f["name"] else f["name"]
        # 날짜로 시작하는 메모(2026-11-20_…)는 날짜 뒤 첫 글자를 쓴다
        f["initial"] = next((ch for ch in f["title"] if ch.isalpha()), "?")
        try:
            parts = Path(f["path"]).relative_to(root).parts[:-1] if root else ()
        except ValueError:
            parts = ()
        f["subfolder"] = parts[0] if parts and parts[0] != f["kind_label"] else None
        orig = by_id.get(f["dup_of_id"]) if f["dup_of_id"] else None
        f["dup_name"] = orig["name"] if orig else None
        f["ratio"] = round(100 * f["sent_chars"] / f["raw_chars"]) if f["raw_chars"] else None
    files.sort(key=lambda f: (f["dup_of_id"] is not None,
                              0 if f["extract_method"] == "ocr_empty" or f["low_conf"] else STATUS_ORDER.get(f["status"], 1),
                              f["name"]))
    return files


def _saved_links(conn) -> list[dict]:
    from app.services.ingest import links
    return links.saved_links(conn)


def _page(request: Request, message: str | None = None, error: str | None = None, memo: dict | None = None) -> HTMLResponse:
    conn = request.app.state.db
    overview = materials_overview(conn)
    folder = get_setting(conn, FOLDER_KEY)
    overview["files"] = _decorate_files(overview["files"], folder)
    page = dict(nav_page("/materials"))
    profile = profile_store.profile_view(conn)
    for f in profile["fields"]:
        f["private"] = f["key"] in PRIVATE_KEYS
    live = [f for f in overview["files"] if not f["dup_of_id"] and not f["skip"]]   # 같은 파일·동생이 뺀 파일은 묻지 않는다
    checks = {
        "conflicts": profile["conflicts"],
        "ocr": [f for f in live if f["status"] == "ocr_check"],
        "errors": [f for f in live if f["status"] == "error"],
        "no_text": [f for f in live if f["extract_method"] == "ocr_empty"],
        "low_conf": [f for f in live if f["low_conf"]],
        "warnings": warning_files(conn),
        "unsupported": overview["unsupported"],
    }
    ledger = ledger_view(conn)
    watch = request.app.state.watcher.state()
    checks["exp_conflicts"] = ledger["conflicts"]
    checks["unclassified"] = ledger["unclassified"]
    checks["ledger_error"] = watch.get("ledger_error")
    checks["ledger_needs_ai"] = watch.get("ledger_no_ai")
    grouped = ("unsupported", "low_conf", "warnings", "exp_conflicts")    # 파일이 많아도 한 줄로 묶어 보여 주는 것
    checks["count"] = (sum(len(v) for k, v in checks.items() if isinstance(v, list) and k not in grouped)
                       + sum(1 for k in grouped if checks[k])
                       + (1 if checks["unclassified"] else 0)
                       + (1 if checks["ledger_error"] else 0))
    all_t, sent_t = overview["all_tokens"], overview["tokens"]
    overview["saved_pct"] = round(100 * (all_t - sent_t) / all_t) if all_t else 0
    return templates.TemplateResponse(
        request,
        "materials.html",
        {
            "nav": NAV, "page": page, "folder": folder, "o": overview, "message": message, "error": error,
            "profile": profile, "checks": checks, "watch": watch, "ledger": ledger,
            "open_questions": eq_open(conn), "memo": memo or {}, "links": _saved_links(conn),
            "notion": {"page_url": get_setting(conn, "notion.page_url"), "last_export": get_setting(conn, "notion.last_export")},
        },
    )


@router.get("/materials/status")
def status(request: Request) -> JSONResponse:
    """화면이 몇 초마다 묻는다. version 이 바뀌면 새로 읽은 게 있다는 뜻이라 화면을 새로 그린다."""
    return JSONResponse(request.app.state.watcher.state())


@router.get("/materials", response_class=HTMLResponse)
def materials(request: Request):
    message = getattr(request.app.state, "flash", None)
    request.app.state.flash = None
    return _page(request, message=message)


@router.post("/materials/folder")
def set_folder(request: Request, folder: str = Form(...)):
    path = Path(folder.strip().strip('"'))
    if not path.is_dir():
        return _page(request, error=f"폴더를 찾을 수 없어요: {path}")
    set_setting(request.app.state.db, FOLDER_KEY, str(path.resolve()))
    watcher = request.app.state.watcher
    if watcher.running:     # 폴더 감시가 뒤에서 읽는다. 화면은 바로 돌려주고 진행 상황을 보여 준다
        request.app.state.db.commit()
        watcher.status = "reading"
        watcher.poke()
        request.app.state.flash = "폴더를 연결했어요. 파일을 하나씩 읽고 있어요. AI 없이 이 컴퓨터 안에서 읽어요."
        return RedirectResponse("/materials", status_code=303)
    return rescan(request)


@router.get("/materials/browse", response_class=HTMLResponse)
def browse(request: Request, path: str = ""):
    """「폴더 고르기」: 앱 화면 안에서 폴더를 눌러 들어가며 고른다(윈도우 창은 브라우저 뒤로 숨어서 안 씀)."""
    from app.services import folders
    conn = request.app.state.db
    current = get_setting(conn, FOLDER_KEY)
    view = folders.listing(path or current or "")
    return templates.TemplateResponse(request, "browse.html", {
        "nav": NAV, "page": dict(nav_page("/materials")), "v": view, "starts": folders.starts(), "current": current})


@router.post("/materials/pick")
def pick(request: Request):
    """예전 버튼(열어 둔 화면)에서 오면 앱 안 폴더 고르기로 보낸다."""
    return RedirectResponse("/materials/browse", status_code=303)


@router.post("/materials/rescan")
def rescan(request: Request):
    conn = request.app.state.db
    folder = get_setting(conn, FOLDER_KEY)
    if not folder:
        return _page(request, error="먼저 취업 폴더를 골라 주세요.")
    try:
        s = read_folder(conn, Path(folder))
    except FileNotFoundError as e:
        return _page(request, error=str(e))
    if has_changes(s):
        request.app.state.watcher.mark_changed()
    request.app.state.watcher.poke()
    parts = [f"새로 읽은 파일 {s.read}개"]
    if s.scan.unsupported:
        parts.append(f"읽을 수 없는 형식 {len(s.scan.unsupported)}개")
    if s.scan.duplicates:
        parts.append(f"같은 내용이라 건너뛴 파일 {len(s.scan.duplicates)}개")
    if s.ocr_check:
        parts.append(f"글자 인식이 필요한 파일 {s.ocr_check}개")
    if s.errors:
        parts.append(f"읽지 못한 파일 {s.errors}개")
    if s.scan.removed:
        parts.append(f"폴더에서 사라진 파일 {s.scan.removed}개")
    request.app.state.flash = ", ".join(parts)
    return RedirectResponse("/materials?done=1", status_code=303)


@router.post("/profile-fields/{field_id}/confirm")
def confirm_field(request: Request, field_id: int):
    try:
        profile_store.confirm(request.app.state.db, field_id)
    except KeyError:
        request.app.state.flash = "이미 바뀐 항목이에요. 화면을 다시 확인해 주세요."
    return RedirectResponse("/materials", status_code=303)


@router.post("/profile/{key}/edit")
def edit_profile_value(request: Request, key: str, value: str = Form("")):
    try:
        profile_store.set_value(request.app.state.db, key, value)
        request.app.state.flash = "고친 값으로 바꿨어요. 파일을 다시 읽어도 이 값을 써요."
    except KeyError:
        request.app.state.flash = "이 항목은 고칠 수 없어요."
    except ValueError as e:
        request.app.state.flash = str(e)
    return RedirectResponse("/materials#profile", status_code=303)


@router.post("/profile/{key}/unconfirm")
def unconfirm_profile_value(request: Request, key: str):
    profile_store.unconfirm(request.app.state.db, key)
    request.app.state.flash = "자료에서 읽은 값으로 되돌렸어요."
    return RedirectResponse("/materials#profile", status_code=303)


EXCLUDE_LABELS = {"boilerplate": "안내문", "duplicate": "같은 파일 안 반복", "user": "직접 뺌", "copy": "다른 파일과 같은 내용"}


@router.get("/materials/files/{file_id}", response_class=HTMLResponse)
def file_page(request: Request, file_id: int):
    conn = request.app.state.db
    detail = file_detail(conn, file_id)
    if detail is None:
        return RedirectResponse("/materials", status_code=303)
    page = dict(nav_page("/materials"))
    page["headline"] = f"{detail['file']['name']}"
    flash, request.app.state.flash = request.app.state.flash, None
    return templates.TemplateResponse(
        request,
        "material_file.html",
        {"nav": NAV, "page": page, "d": detail, "labels": EXCLUDE_LABELS, "message": flash},
    )


@router.get("/materials/files/{file_id}/original")
def original_image(request: Request, file_id: int):
    """사진 원본을 화면에 보여 준다(글자 인식 결과와 비교용). 기록에 있는 사진 파일만, 읽기만 한다."""
    row = request.app.state.db.execute("SELECT path, kind FROM source_files WHERE id = ?", (file_id,)).fetchone()
    if row is None or row["kind"] != "image" or not Path(row["path"]).is_file():
        return JSONResponse({"error": "not found"}, status_code=404)
    return FileResponse(row["path"])


@router.post("/chunks/{chunk_id}/exclude")
def exclude_chunk(request: Request, chunk_id: int):
    file_id = set_chunk_excluded(request.app.state.db, chunk_id, True)
    return RedirectResponse(f"/materials/files/{file_id}#c{chunk_id}", status_code=303)


@router.post("/chunks/{chunk_id}/include")
def include_chunk(request: Request, chunk_id: int):
    file_id = set_chunk_excluded(request.app.state.db, chunk_id, False)
    return RedirectResponse(f"/materials/files/{file_id}#c{chunk_id}", status_code=303)


@router.post("/materials/files/{file_id}/skip")
def toggle_skip(request: Request, file_id: int, on: int = Form(...)):
    """파일을 통째로 빼거나 다시 넣는다. 원본은 그대로."""
    from app.services.ingest.pipeline import set_file_skip
    conn = request.app.state.db
    if not conn.execute("SELECT 1 FROM source_files WHERE id = ?", (file_id,)).fetchone():
        return RedirectResponse("/materials", status_code=303)
    n = set_file_skip(conn, file_id, bool(on))
    if on:
        request.app.state.flash = "이 파일을 뺐어요. AI에 보내지 않아요." + (f" 이 파일에서만 나온 경험 {n}개도 숨겼어요." if n else "")
    else:
        request.app.state.flash = "이 파일을 다시 넣었어요." + (f" 숨겼던 경험 {n}개가 돌아왔어요." if n else " 다음 장부 정리 때 반영돼요.")
        request.app.state.watcher.mark_changed()
    return RedirectResponse(f"/materials/files/{file_id}", status_code=303)


@router.post("/materials/files/{file_id}/send-raw")
def toggle_send_raw(request: Request, file_id: int, on: int = Form(...)):
    set_send_raw(request.app.state.db, file_id, bool(on))
    return RedirectResponse(f"/materials/files/{file_id}", status_code=303)


def _read_after_add(request: Request, what: str) -> RedirectResponse:
    conn = request.app.state.db
    folder = get_setting(conn, FOLDER_KEY)
    if has_changes(read_folder(conn, Path(folder))):
        request.app.state.watcher.mark_changed()
    request.app.state.flash = what
    return RedirectResponse("/materials", status_code=303)


def _staging(request: Request) -> Path:
    return request.app.state.paths.data_dir / "memo_staging"


async def _take_files(request: Request, att: str, drop: list[str], files: list[UploadFile]) -> tuple[str, list[str]]:
    """올린 첨부를 맡기고(화면을 다시 그려도 남게) 동생이 뺀 것은 지운다. (묶음 표, 못 넣은 까닭들)."""
    got = [(f.filename or "", await f.read()) for f in files or [] if f.filename]
    token, errors = inbox.stage(_staging(request), att, got)
    inbox.unstage(_staging(request), token, drop)
    return token, errors


def _memo_keep(request: Request, title: str, body: str, token: str, **more) -> dict:
    """못 넣었을 때 적은 글과 맡긴 첨부를 칸에 다시 둔다."""
    return {"title": title, "body": body, "att": token,
            "files": [p.name for p in inbox.staged(_staging(request), token)], **more}


@router.post("/materials/memo")
async def add_memo(request: Request, title: str = Form(""), body: str = Form(""), att: str = Form(""),
                   drop: list[str] = Form([]), files: list[UploadFile] = File([])):
    conn = request.app.state.db
    folder = get_setting(conn, FOLDER_KEY)
    token, errors = await _take_files(request, att, drop, files)
    keep = _memo_keep(request, title, body, token)
    if errors:
        return _page(request, error=" ".join(errors), memo=keep)
    if not folder:
        return _page(request, error="먼저 취업 폴더를 골라 주세요. 메모는 그 폴더에 저장돼요.", memo=keep)
    try:
        path = save_memo(Path(folder), title, body, inbox.staged(_staging(request), token))
    except InboxError as e:
        return _page(request, error=str(e), memo=keep)
    n = len(keep["files"])
    if path.is_dir():
        what = f"첨부 {n}개를 폴더의 {path.name}/ 에 저장하고 읽었어요."
    else:
        what = f"메모를 폴더에 저장하고 읽었어요: {path.parent.name}/{path.name}" + (f" · 첨부 {n}개를 같이 묶었어요" if n else "")
    # 첨부의 글자 인식은 시간이 걸리므로 화면 서버(이벤트 루프)를 막지 않게 스레드에서 읽는다
    return await run_in_threadpool(_read_after_add, request, what)


def _attachment_texts(conn, paths: list[Path]) -> list[tuple[str, str]]:
    """맡긴 첨부의 글(초안 정리용, 저장 안 함). 사진·스캔은 이 PC 의 글자 인식으로."""
    from app.services.ingest import ocr as ocr_mod
    from app.services.ingest.extract import ExtractError, extract
    from app.services.ingest.scan import KIND_BY_SUFFIX
    engine, _why = ocr_mod.get_engine()
    out = []
    for p in paths:
        try:
            blocks = extract(p, KIND_BY_SUFFIX.get(p.suffix.lower(), "etc"),
                             ocr=ocr_mod.CachedOcr(engine, conn) if engine else None)
        except ExtractError:
            continue
        out.append((p.name, "\n".join(b.text for b in blocks if b.text.strip())))
    return out


@router.post("/materials/memo/draft")
async def draft_memo(request: Request, title: str = Form(""), body: str = Form(""), att: str = Form(""),
                     drop: list[str] = Form([]), files: list[UploadFile] = File([])):
    """마구 적은 메모(와 첨부 글)를 경험 틀로 다시 써서 메모 칸에 넣기만 한다(저장은 동생이)."""
    from app.services.ingest import memo_draft
    from app.services.llm.client import LLMError
    conn = request.app.state.db
    token, errors = await _take_files(request, att, drop, files)
    if errors:
        return _page(request, error=" ".join(errors), memo=_memo_keep(request, title, body, token))
    texts = await run_in_threadpool(_attachment_texts, conn, inbox.staged(_staging(request), token))
    try:
        d = await run_in_threadpool(memo_draft.draft, conn, body, None, texts)
    except (memo_draft.MemoDraftError, LLMError) as e:
        return _page(request, error=str(e), memo=_memo_keep(request, title, body, token))
    return _page(
        request,
        message="메모를 경험 초안으로 정리했어요. 「［모름］」 칸은 아는 만큼 채우고 「메모 저장」을 눌러 주세요. 못 채운 칸은 저장할 때 빠져요.",
        memo=_memo_keep(request, title or d["title"], d["markdown"], token, before=body, drafted=True),
    )


@router.post("/md/preview")
def preview_md(body: str = Form("")):
    """MD 에디터 미리 보기(메모·회사 분석). 모든 글을 먼저 이스케이프한다."""
    from app.routes.markdown import md
    return HTMLResponse(str(md(body)) or '<p class="muted">적은 내용이 없어요.</p>')


@router.post("/materials/photos")
async def add_photos(request: Request, files: list[UploadFile] = File(...)):
    conn = request.app.state.db
    folder = get_setting(conn, FOLDER_KEY)
    if not folder:
        return _page(request, error="먼저 취업 폴더를 골라 주세요. 사진은 그 폴더에 저장돼요.")
    saved, errors = [], []
    for f in files:
        try:
            saved.append(save_image(Path(folder), f.filename or "image.png", await f.read()))
        except InboxError as e:
            errors.append(str(e))
    if not saved:
        return _page(request, error=" ".join(errors) or "넣은 사진이 없어요.")
    msg = f"사진 {len(saved)}장을 폴더의 사진/ 에 저장하고 글자를 읽었어요."
    if errors:
        msg += " 못 넣은 파일: " + " ".join(errors)
    # 글자 인식은 시간이 걸리므로 화면 서버(이벤트 루프)를 막지 않게 스레드에서 읽는다
    return await run_in_threadpool(_read_after_add, request, msg)


def eq_open(conn) -> int:
    _sync_questions(conn)
    return _open_count(conn)


# ---------------------------------------------------------------- F-31 주소로 넣기

def _ocr(conn):
    from app.services.ingest import ocr as ocr_mod
    engine, _why = ocr_mod.get_engine()
    return ocr_mod.CachedOcr(engine, conn) if engine else None


@router.post("/materials/link")
def add_link(request: Request, url: str = Form("")):
    """주소 하나. 글이면 바로 저장하고 읽고, 목록 주소(블로그 첫 화면·GitHub 사용자)면 고를 목록을 보여 준다."""
    from app.services.ingest import links
    conn = request.app.state.db
    folder = get_setting(conn, FOLDER_KEY)
    if not folder:
        return _page(request, error="먼저 취업 폴더를 골라 주세요. 가져온 글은 그 폴더에 저장돼요.")
    try:
        got = links.add(conn, Path(folder), url, ocr=_ocr(conn))
    except links.LinkError as e:
        return _page(request, error=str(e), memo={"link": url})
    if "pick" in got:
        return _page(request, message=f"{got['from']} {len(got['pick'])}개를 찾았어요. 넣을 것을 골라 주세요.",
                     memo={"link": url, "pick": got["pick"], "pick_from": got["from"]})
    path, state = got["saved"][0]
    what = {"new": "주소의 글을 폴더에 저장하고 읽었어요", "updated": "바뀐 글로 고쳐 저장했어요",
            "same": "전에 넣은 글과 같아서 그대로 뒀어요"}[state]
    return _read_after_add(request, f"{what}: {path.parent.name}/{path.name}")


def _links_job(request: Request, label: str, work) -> RedirectResponse:
    """여러 글을 읽는 일은 뒤에서(화면을 떠나도 계속). 끝나면 폴더를 다시 읽는다."""
    from app.services import jobs
    folder = Path(get_setting(request.app.state.db, FOLDER_KEY))
    watcher = request.app.state.watcher

    def run(conn) -> str:
        msg = work(conn, folder)
        if has_changes(read_folder(conn, folder)):
            watcher.mark_changed()
        return msg
    jobs.start_for(request, "links", label, run, hint="글 하나에 몇 초씩 걸려요", short="주소 글 가져오기")
    return RedirectResponse("/materials", status_code=303)


@router.post("/materials/link/pick")
def pick_links(request: Request, urls: list[str] = Form([])):
    from app.services.ingest import links
    if not get_setting(request.app.state.db, FOLDER_KEY):
        return _page(request, error="먼저 취업 폴더를 골라 주세요.")
    urls = [u for u in urls if u.startswith("http")][: links.MAX_PICK]
    if not urls:
        return _page(request, error="넣을 글을 하나 이상 골라 주세요.")

    def work(conn, folder) -> str:
        done, errors = 0, []
        for u in urls:
            try:
                got = links.add(conn, folder, u, ocr=_ocr(conn))
            except links.LinkError as e:
                errors.append(str(e))
                continue
            done += len(got.get("saved", []))
        return f"고른 글 {done}개를 폴더의 링크/ 에 저장하고 읽었어요." + (f" 못 읽은 글 {len(errors)}개: {errors[0]}" if errors else "")
    return _links_job(request, f"고른 글 {len(urls)}개 가져오기", work)


@router.post("/materials/link/refresh")
def refresh_links(request: Request):
    from app.services.ingest import links
    if not get_setting(request.app.state.db, FOLDER_KEY):
        return _page(request, error="먼저 취업 폴더를 골라 주세요.")

    def work(conn, folder) -> str:
        changed, same, errors = links.refresh(conn, folder, ocr=_ocr(conn))
        msg = f"넣은 주소를 다시 읽었어요. 바뀐 글 {changed}개, 그대로 {same}개."
        return msg + (f" 못 읽은 것: {errors[0]}" if errors else "")
    return _links_job(request, "넣은 주소 다시 가져오기", work)


# F-32 폴더 정리하기 ---------------------------------------------------------

TIDY_GROUPS = [("경험", "경험"), ("이력과 서류", "이력과 서류"), ("자소서", "자소서"), ("보관함", "보관함"),
               ("미분류", "미분류"), ("", "그대로 두는 파일")]


def _tidy_page(request: Request, message: str | None = None, error: str | None = None) -> HTMLResponse:
    from app.services.ingest import tidy
    from app.services.ledger.update import pending_paragraphs
    conn = request.app.state.db
    folder = get_setting(conn, FOLDER_KEY)
    if not folder:
        return RedirectResponse("/materials", status_code=303)
    data_dir = request.app.state.paths.data_dir
    try:
        units = tidy.plan(conn, Path(folder))
    except tidy.TidyError as e:
        return _page(request, error=str(e))
    known = [k for k, _ in TIDY_GROUPS if k]
    groups = [{"key": k, "label": label, "rows": [u for u in units if u.moves and u.dest.split("/")[0] == k]}
              for k, label in TIDY_GROUPS if k]
    groups.append({"key": "other", "label": "그 밖의 폴더",
                   "rows": [u for u in units if u.moves and u.dest.split("/")[0] not in known]})
    groups.append({"key": "stay", "label": "그대로 두는 파일", "rows": [u for u in units if not u.moves]})
    for g in groups:
        g["n"] = sum(len(u.files) for u in g["rows"])
    page = dict(nav_page("/materials"))
    return templates.TemplateResponse(request, "tidy.html", {
        "nav": NAV, "page": page, "folder": folder, "groups": [g for g in groups if g["rows"]],
        "units": units, "choices": tidy.choices(conn, units),
        "n_files": sum(len(u.files) for u in units), "n_move": sum(len(u.files) for u in units if u.moves),
        "n_stay": sum(len(u.files) for u in units if not u.moves),
        "pending": len(pending_paragraphs(conn)), "last": tidy.last(conn, data_dir),
        "message": message, "error": error,
    })


@router.get("/materials/tidy", response_class=HTMLResponse)
def tidy_page(request: Request):
    message = getattr(request.app.state, "flash", None)
    request.app.state.flash = None
    return _tidy_page(request, message=message)


@router.post("/materials/tidy/run")
async def tidy_run(request: Request):
    from app.services.ingest import tidy
    conn = request.app.state.db
    folder = get_setting(conn, FOLDER_KEY)
    if not folder:
        return RedirectResponse("/materials", status_code=303)
    form = await request.form()
    dests = dict(zip(form.getlist("unit"), form.getlist("dest")))
    try:
        r = await run_in_threadpool(tidy.run, conn, Path(folder), request.app.state.paths.data_dir, dests)
    except (tidy.TidyError, OSError) as e:
        return _tidy_page(request, error=f"정리하지 못했어요. {e}" if isinstance(e, OSError) else str(e))
    request.app.state.watcher.mark_changed()
    msg = (f"파일 {r['files']}개를 옮겼어요. 정리 전과 뒤 모두 {r['total']}개로 빠진 파일이 없어요."
           if r["files"] else "옮길 파일이 없었어요.")
    if r["shortcuts"]:
        msg += f" 다른 경험 폴더에 바로 가기 {r['shortcuts']}개를 두었어요."
    request.app.state.flash = msg
    return RedirectResponse("/materials/tidy", status_code=303)


@router.post("/materials/tidy/undo")
def tidy_undo(request: Request):
    from app.services.ingest import tidy
    conn = request.app.state.db
    folder = get_setting(conn, FOLDER_KEY)
    if not folder:
        return RedirectResponse("/materials", status_code=303)
    try:
        r = tidy.undo(conn, Path(folder), request.app.state.paths.data_dir)
    except (tidy.TidyError, OSError) as e:
        return _tidy_page(request, error=str(e))
    request.app.state.watcher.mark_changed()
    msg = f"파일 {r['back']}개를 원래 자리로 돌려놨어요."
    if r["missed"]:
        msg += f" {r['missed']}개는 그 사이 옮겨졌거나 같은 이름이 있어 그대로 뒀어요."
    request.app.state.flash = msg
    return RedirectResponse("/materials/tidy", status_code=303)
