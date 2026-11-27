"""T-01 내 자료: 취업 폴더 연결, 다시 읽기, 읽은 결과 보기."""

from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from app.db.settings import get_setting, set_setting
from app.routes.pages import NAV, nav_page, templates
from app.services.ingest.pipeline import (
    file_detail,
    materials_overview,
    read_folder,
    set_chunk_excluded,
    set_send_raw,
)
from app.services.profile import store as profile_store

router = APIRouter()
FOLDER_KEY = "materials.folder"


def _page(request: Request, message: str | None = None, error: str | None = None) -> HTMLResponse:
    conn = request.app.state.db
    overview = materials_overview(conn)
    folder = get_setting(conn, FOLDER_KEY)
    page = dict(nav_page("/materials"))
    if folder and overview["total"]:
        page["headline"] = f"자료 {overview['read']}개를 읽었어요"
    return templates.TemplateResponse(
        request,
        "materials.html",
        {
            "nav": NAV, "page": page, "folder": folder, "o": overview, "message": message, "error": error,
            "profile": profile_store.profile_view(conn),
        },
    )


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
    return rescan(request)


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


EXCLUDE_LABELS = {"boilerplate": "안내문", "duplicate": "같은 파일 안 반복", "user": "직접 뺌"}


@router.get("/materials/files/{file_id}", response_class=HTMLResponse)
def file_page(request: Request, file_id: int):
    conn = request.app.state.db
    detail = file_detail(conn, file_id)
    if detail is None:
        return RedirectResponse("/materials", status_code=303)
    page = dict(nav_page("/materials"))
    page["headline"] = f"{detail['file']['name']}"
    return templates.TemplateResponse(
        request,
        "material_file.html",
        {"nav": NAV, "page": page, "d": detail, "labels": EXCLUDE_LABELS},
    )


@router.post("/chunks/{chunk_id}/exclude")
def exclude_chunk(request: Request, chunk_id: int):
    file_id = set_chunk_excluded(request.app.state.db, chunk_id, True)
    return RedirectResponse(f"/materials/files/{file_id}#c{chunk_id}", status_code=303)


@router.post("/chunks/{chunk_id}/include")
def include_chunk(request: Request, chunk_id: int):
    file_id = set_chunk_excluded(request.app.state.db, chunk_id, False)
    return RedirectResponse(f"/materials/files/{file_id}#c{chunk_id}", status_code=303)


@router.post("/materials/files/{file_id}/send-raw")
def toggle_send_raw(request: Request, file_id: int, on: int = Form(...)):
    set_send_raw(request.app.state.db, file_id, bool(on))
    return RedirectResponse(f"/materials/files/{file_id}", status_code=303)
