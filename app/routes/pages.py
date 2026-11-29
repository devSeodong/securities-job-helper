"""상단 탭 다섯 개의 빈 화면. 각 화면은 기능 작업에서 채운다 (노션 「화면 정의서」 T-01~T-08)."""

from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates

from app.config import resource_dir

router = APIRouter()
templates = Jinja2Templates(directory=resource_dir() / "templates")
from app.routes.markdown import md  # noqa: E402
templates.env.filters["md"] = md


def ai_usage(request) -> str:
    """상단 오른쪽 「이번 달 AI N번 / 한도」(F-19)."""
    try:
        from app.services.llm import usage
        return usage.nav_text(request.app.state.db)
    except Exception:      # 화면은 사용량 때문에 깨지지 않는다
        return ""


templates.env.globals["ai_usage"] = ai_usage


def _static_version() -> str:
    """app.css 가 바뀌면 주소도 바뀌게(?v=…) 해서 브라우저에 남은 옛 스타일을 안 쓰게 한다."""
    import hashlib
    try:
        return hashlib.sha256((resource_dir() / "static" / "app.css").read_bytes()).hexdigest()[:10]
    except OSError:
        return "0"


templates.env.globals["static_v"] = _static_version()

NAV = [
    {"path": "/", "label": "오늘의 공고", "screen": "T-02", "headline": "오늘 볼 공고를 모으고 있어요"},
    {"path": "/materials", "label": "내 자료", "screen": "T-01", "headline": "취업 폴더를 연결해 주세요", "sub": "폴더 안 파일은 읽기만 하고, 원본은 바꾸지 않아요"},
    {"path": "/experiences", "label": "내 경험", "screen": "T-01", "headline": "아직 정리된 경험이 없어요"},
    {"path": "/questions", "label": "답변할 질문", "screen": "T-04", "headline": "아직 답할 질문이 없어요"},
    {"path": "/applications", "label": "지원 현황", "screen": "T-07", "headline": "아직 지원한 곳이 없어요"},
    {"path": "/settings", "label": "설정", "screen": "T-08", "headline": "AI와 수집 설정"},
]


def nav_page(path: str) -> dict:
    return next(n for n in NAV if n["path"] == path)


def _render(request: Request, path: str) -> HTMLResponse:
    page = nav_page(path)
    return templates.TemplateResponse(
        request,
        "placeholder.html",
        {"nav": NAV, "page": page},
    )



