"""F-14 양식 채우기 (T-06). DOCX·HWPX 지원서 양식을 올려 작성본을 만든다."""

from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, File, Form, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse
from starlette.concurrency import run_in_threadpool

from app.routes.pages import NAV, nav_page, templates
from app.services.forms import store
from app.services.forms.doc import FormError

router = APIRouter()
MAX_BYTES = 20 * 1024 * 1024


def _flash(request: Request):
    msg = getattr(request.app.state, "flash", None)
    request.app.state.flash = None
    return msg


@router.post("/postings/{pid}/forms")
async def upload_form(request: Request, pid: int, file: UploadFile = File(...)):
    data = await file.read()
    if len(data) > MAX_BYTES:
        request.app.state.flash = "양식 파일이 너무 커요(20MB까지)."
        return RedirectResponse(f"/postings/{pid}#forms", status_code=303)
    try:
        fid = await run_in_threadpool(store.add_form, request.app.state.db, request.app.state.paths.data_dir,
                                      pid, file.filename or "양식", data, getattr(request.app.state, "llm_provider", None))
    except FormError as e:
        request.app.state.flash = str(e)
        return RedirectResponse(f"/postings/{pid}#forms", status_code=303)
    return RedirectResponse(f"/forms/{fid}", status_code=303)


@router.get("/forms/{fid}", response_class=HTMLResponse)
def form_page(request: Request, fid: int):
    try:
        v = store.view(request.app.state.db, fid)
    except KeyError:
        return RedirectResponse("/", status_code=303)
    page = dict(nav_page("/"))
    return templates.TemplateResponse(request, "form.html", {"nav": NAV, "page": page, "v": v, "message": _flash(request)})


@router.post("/forms/{fid}/fields")
def set_field(request: Request, fid: int, field_id: str = Form(...), key: str = Form(""), value: str = Form("")):
    try:
        store.set_field(request.app.state.db, fid, field_id, key=key, manual=value)
    except KeyError:
        return RedirectResponse("/", status_code=303)
    return RedirectResponse(f"/forms/{fid}#{store.anchor(field_id)}", status_code=303)


@router.post("/forms/{fid}/fill")
def fill(request: Request, fid: int):
    try:
        r = store.fill(request.app.state.db, request.app.state.paths.outputs_dir, fid)
        msg = f"작성본을 만들었어요. 칸 {r['written']}개를 채웠어요."
        if r["check"]["empty"]:
            msg += f" 비운 칸 {len(r['check']['empty'])}개는 직접 넣어 주세요."
        request.app.state.flash = msg
    except KeyError:
        return RedirectResponse("/", status_code=303)
    except FormError as e:
        request.app.state.flash = str(e)
    return RedirectResponse(f"/forms/{fid}", status_code=303)


@router.get("/forms/{fid}/download")
def download(request: Request, fid: int):
    row = request.app.state.db.execute(
        "SELECT output_path FROM fill_runs WHERE form_id = ? AND output_path IS NOT NULL ORDER BY id DESC LIMIT 1", (fid,)).fetchone()
    if row is None or not Path(row[0]).exists():
        return RedirectResponse(f"/forms/{fid}", status_code=303)
    return FileResponse(row[0], filename=Path(row[0]).name)
