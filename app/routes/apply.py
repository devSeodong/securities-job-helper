"""F-16·F-23 웹 지원서 (T-06 웹). 칸 읽기·채우기는 크롬 확장 옆 패널이 동생의 평소 크롬에서 한다
(`app/extension/`, 앱 창구는 `routes/ext.py`). 이 화면은 쓰는 방법과 마지막으로 읽은 화면 요약."""

from __future__ import annotations

import subprocess
import sys

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from app.config import resource_dir
from app.db.settings import get_setting
from app.routes.pages import NAV, nav_page, templates
from app.services.apply import web
from app.services.postings import store

router = APIRouter()


def ext_dir():
    return resource_dir() / "extension"


def ext_seen(conn) -> str:
    return get_setting(conn, "ext.last_seen") or ""


@router.get("/postings/{pid}/apply", response_class=HTMLResponse)
def apply_page(request: Request, pid: int):
    conn = request.app.state.db
    p = store.detail(conn, pid)
    if p is None:
        return RedirectResponse("/", status_code=303)
    scan = web.SCANS.get(pid)
    url = get_setting(conn, f"apply.url.{pid}") or p.get("canonical_url") or ""
    page = dict(nav_page("/"))
    if scan:
        c = web.summary(scan["rows"])
        page["headline"] = f"{scan['at']}에 읽은 화면에서 칸 {len(scan['rows'])}개 중 {c['ready']}개를 채울 수 있었어요"
    else:
        page["headline"] = "평소 크롬에서 지원서를 열고 옆 패널로 채워요"
    return templates.TemplateResponse(request, "apply.html", {
        "nav": NAV, "page": page, "p": p, "scan": scan, "url": url, "seen": ext_seen(conn),
        "summary": web.summary(scan["rows"]) if scan else None,
        "entry": web.entry_steps(scan["rows"]) if scan else None})


@router.post("/settings/extension/open")
def open_ext_folder(request: Request):
    """확장 폴더를 탐색기(Finder)로 연다. 크롬 「압축해제된 확장 프로그램 로드」에서 이 폴더를 고른다."""
    path = str(ext_dir())
    try:
        if sys.platform.startswith("win"):
            subprocess.Popen(["explorer", path])
        elif sys.platform == "darwin":
            subprocess.Popen(["open", path])
        else:
            subprocess.Popen(["xdg-open", path])
        request.app.state.flash = "확장 폴더를 열었어요. 크롬에서 이 폴더를 골라 주세요."
    except OSError:
        request.app.state.flash = f"폴더를 열지 못했어요. 크롬에서 이 폴더를 직접 골라 주세요: {path}"
    return RedirectResponse("/settings#extension", status_code=303)
