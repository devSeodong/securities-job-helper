"""상단 탭 다섯 개의 빈 화면. 각 화면은 기능 작업에서 채운다 (노션 「화면 정의서」 T-01~T-08)."""

from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates

from app.config import resource_dir

router = APIRouter()
templates = Jinja2Templates(directory=resource_dir() / "templates")

NAV = [
    {"path": "/", "label": "오늘의 공고", "screen": "T-02", "headline": "오늘 볼 공고를 모으고 있어요"},
    {"path": "/materials", "label": "내 자료", "screen": "T-01", "headline": "취업 폴더를 연결해 주세요"},
    {"path": "/questions", "label": "답변할 질문", "screen": "T-04", "headline": "아직 답할 질문이 없어요"},
    {"path": "/applications", "label": "지원 현황", "screen": "T-07", "headline": "아직 지원한 곳이 없어요"},
    {"path": "/settings", "label": "설정", "screen": "T-08", "headline": "AI와 수집 설정"},
]


def _render(request: Request, path: str) -> HTMLResponse:
    page = next(n for n in NAV if n["path"] == path)
    return templates.TemplateResponse(
        request,
        "placeholder.html",
        {"nav": NAV, "page": page},
    )


@router.get("/", response_class=HTMLResponse)
def postings(request: Request):
    return _render(request, "/")


@router.get("/materials", response_class=HTMLResponse)
def materials(request: Request):
    return _render(request, "/materials")


@router.get("/questions", response_class=HTMLResponse)
def questions(request: Request):
    return _render(request, "/questions")


@router.get("/applications", response_class=HTMLResponse)
def applications(request: Request):
    return _render(request, "/applications")


@router.get("/settings", response_class=HTMLResponse)
def settings(request: Request):
    return _render(request, "/settings")
