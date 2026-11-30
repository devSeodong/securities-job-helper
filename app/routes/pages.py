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


def nav_counts(request) -> dict:
    """왼쪽 메뉴 옆 숫자. 하나가 실패해도 화면은 그린다."""
    q = {
        "/": "SELECT COUNT(*) FROM postings WHERE status NOT IN ('submitted', 'result')",
        "/applications": "SELECT COUNT(*) FROM postings WHERE status NOT IN ('new')",
        "/materials": "SELECT COUNT(*) FROM source_files WHERE dup_of_id IS NULL",
        "/experiences": "SELECT COUNT(*) FROM experiences",
        "/resume": "SELECT COUNT(*) FROM resume_items WHERE source != 'hidden'",
        "/questions": "SELECT COUNT(*) FROM questions WHERE origin IN ('experience', 'essay') AND status = 'open'",
    }
    out = {}
    try:
        conn = request.app.state.db
    except Exception:
        return out
    for path, sql in q.items():
        try:
            n = conn.execute(sql).fetchone()[0]
            if n:
                out[path] = n
        except Exception:
            pass
    return out


def nav_last(request) -> str:
    """왼쪽 메뉴 아래 「마지막 정리 오늘 오후 1:12」."""
    try:
        from app.services.ledger.update import last_run
        run = last_run(request.app.state.db)
        return run["when"] if run else ""
    except Exception:
        return ""


templates.env.globals["nav_counts"] = nav_counts
templates.env.globals["nav_last"] = nav_last

THEMES = ("light", "dark")


def ui_theme(request) -> str:
    """화면 밝기: 밝게 · 어둡게(설정 ui.theme). 브라우저 설정은 따르지 않는다."""
    try:
        from app.db.settings import get_setting
        t = get_setting(request.app.state.db, "ui.theme")
        return t if t in THEMES else "light"
    except Exception:
        return "light"


templates.env.globals["ui_theme"] = ui_theme


def numbold(text: str | None):
    """성과 글의 숫자만 굵게(파랑). 글은 이스케이프한다."""
    import re
    from markupsafe import Markup, escape
    t = str(escape(text or ""))
    return Markup(re.sub(r"([+\-]?\d[\d,.]*\s?%?)", r"<b>\1</b>", t))


templates.env.filters["numbold"] = numbold


def period_lines(text: str | None) -> list[str]:
    """표의 기간 칸: 「인턴 2026.07 ~ 2026.10, 정규직 2026.10 ~ 재직 중」을 기간마다 한 줄로."""
    import re
    return [p.strip() for p in re.split(r"\s*[,;\n]\s*", short_period(text)) if p.strip()]


def period_split(line: str) -> tuple[str, str]:
    """「인턴 2026.07 ~ 2026.10」 → ("인턴", "2026.07 ~ 2026.10"). 이름표는 위 줄, 날짜는 한 줄로."""
    import re
    m = re.match(r"^(\D*?)\s*(\d.*)$", line)
    return (m.group(1).strip(), m.group(2)) if m and m.group(1).strip() else ("", line)


templates.env.filters["period_lines"] = period_lines
templates.env.filters["period_split"] = period_split


def short_period(text: str | None) -> str:
    """카드용 짧은 기간. 괄호 속 설명을 빼고 2024.07.05 → 2024.07 처럼 날짜를 줄인다."""
    import re
    t = re.sub(r"\s*[(（][^)）]*[)）]", "", text or "").strip()
    t = re.sub(r"(\d{4})[.\-/](\d{1,2})[.\-/]\d{1,2}", lambda m: f"{m[1]}.{int(m[2]):02d}", t)
    t = re.sub(r"\s*[~∼–-]\s*", " ~ ", t)
    return t


templates.env.filters["short_period"] = short_period


def _static_version() -> str:
    """app.css 가 바뀌면 주소도 바뀌게(?v=…) 해서 브라우저에 남은 옛 스타일을 안 쓰게 한다."""
    import hashlib
    try:
        return hashlib.sha256((resource_dir() / "static" / "app.css").read_bytes()).hexdigest()[:10]
    except OSError:
        return "0"


templates.env.globals["static_v"] = _static_version()


def _busy(key: str) -> bool:
    from app.services import jobs as bg
    return bg.running(key)


templates.env.globals["busy"] = _busy   # 화면: 뒤에서 도는 AI 작업이면 버튼 대신 「하는 중」

NAV = [
    {"path": "/", "label": "오늘의 공고", "screen": "T-02", "headline": "오늘 볼 공고를 모으고 있어요"},
    {"path": "/materials", "label": "내 자료", "screen": "T-01", "headline": "취업 폴더를 연결해 주세요", "sub": "폴더 안 파일은 읽기만 하고, 원본은 바꾸지 않아요"},
    {"path": "/experiences", "label": "내 경험", "screen": "T-01", "headline": "아직 정리된 경험이 없어요"},
    {"path": "/resume", "label": "이력서 항목", "screen": "T-01", "headline": "이력서 항목을 정리할 차례예요"},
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





@router.get("/progress")
def progress(request: Request) -> dict:
    """모든 화면 위 진행 막대가 2초마다 묻는다. 지금 도는 일과 몇 번째인지, 남은 시간 어림."""
    import time
    from app.services.ingest.pipeline import PROGRESS as READ
    from app.services.ledger.update import PROGRESS as LEDGER
    watch = request.app.state.watcher.state()
    jobs = []
    finished = []

    def eta(p: dict) -> int | None:
        if p["done"] < 1 or not p.get("started"):
            return None
        per = (time.time() - p["started"]) / p["done"]
        return round(per * max(0, p["total"] - p["done"]))

    if watch["status"] == "reading" and READ["total"]:
        jobs.append({"kind": "read", "short": "자료 읽는 중", "label": "폴더의 자료를 읽고 있어요", "done": READ["done"], "total": READ["total"],
                     "detail": READ["name"], "eta": eta(READ), "unit": "파일"})
    if LEDGER["running"] or watch.get("ledger") == "running":
        jobs.append({"kind": "ledger", "short": "경험 장부 정리 중", "label": "AI가 경험 장부를 정리하고 있어요", "done": LEDGER["done"],
                     "total": LEDGER["total"], "detail": "", "eta": eta(LEDGER), "unit": "번"})
    elif watch.get("ledger") == "waiting":
        jobs.append({"kind": "ledger", "short": "곧 경험 장부 정리", "label": "폴더가 잠잠해지면 경험 장부를 정리할게요", "done": 0, "total": 0,
                     "detail": "", "eta": None, "unit": ""})
    from app.services import jobs as bg
    for j in bg.visible():
        elapsed = round((j["finished"] or time.time()) - j["started"])
        if not j["done"]:
            jobs.append({"kind": "job", "key": j["key"], "short": j["short"], "label": j["label"], "done": 0, "total": 0,
                         "detail": f"{elapsed}초 지났어요" + (f" · {j['hint']}" if j["hint"] else ""),
                         "eta": None, "unit": ""})
        else:
            finished.append({"id": f"{j['key']}@{j['started']}", "key": j["key"], "ok": not j["error"], "text": j["error"] or j["message"] or "끝났어요."})
    return {"jobs": jobs, "finished": finished}
