"""상단 탭 다섯 개의 빈 화면. 각 화면은 기능 작업에서 채운다 (노션 「화면 정의서」 T-01~T-08)."""

from __future__ import annotations

import re

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates

from app.services.josa import attach as josa_attach
from app.config import resource_dir

router = APIRouter()
templates = Jinja2Templates(directory=resource_dir() / "templates")
from app.routes.markdown import md  # noqa: E402

FIELD_NAMES = {"situation": "상황", "role": "역할", "action": "한 일", "result": "결과", "metrics": "숫자", "extra": "보충",
               "title": "제목", "period": "기간"}


def exp_names(conn, text: str | None) -> str:
    """AI 글 속 「E20」「E2.role」 같은 경험 번호를 경험 이름으로 바꾼다(프롬프트에서 카드를 E번호로 부르기 때문)."""
    import re
    text = text or ""
    pat = re.compile(r"(?<![0-9A-Za-z_])E(\d{1,5})(?:\.([a-z_]+))?(?![0-9A-Za-z_])")
    ids = {int(m.group(1)) for m in pat.finditer(text)}
    if not ids or conn is None:
        return text
    q = ",".join("?" * len(ids))
    titles = {r[0]: r[1] for r in conn.execute(f"SELECT id, title FROM experiences WHERE id IN ({q})", tuple(ids))}

    def name(m):
        t = titles.get(int(m.group(1)))
        if not t:
            return m.group(0)
        t = t if len(t) <= 24 else t[:23].rstrip() + "…"
        f = FIELD_NAMES.get(m.group(2) or "")
        return f"「{t}」" + (f" {f}" if f else "")
    return pat.sub(name, text)


from jinja2 import pass_context  # noqa: E402


@pass_context
def md_names(ctx, text):
    """|md 와 같고, 경험 번호는 이름으로."""
    try:
        conn = ctx["request"].app.state.db
    except Exception:
        conn = None
    return md(exp_names(conn, text) if text else text)


templates.env.filters["md"] = md_names


def tip(text: str):
    """설명 글은 화면에 늘어놓지 않고 ? 에 올리면(또는 눌러 포커스하면) 보이게."""
    from markupsafe import Markup, escape
    t = escape(text)
    return Markup(f'<span class="tip" tabindex="0" role="note" aria-label="{t}" data-tip="{t}">?</span>')


templates.env.globals["tip"] = tip


def finder(target, item, hint, group=""):
    """목록 찾기 칸(app.js data-find). 목록 위 줄 오른쪽 끝에 밑줄 하나로 조용히 둔다."""
    from markupsafe import Markup, escape
    n = "find-n-" + re.sub(r"[^a-z0-9]", "", str(target).lower())
    g = f' data-find-group="{escape(group)}"' if group else ""
    return Markup(
        f'<label class="find"><svg viewBox="0 0 16 16" aria-hidden="true"><circle cx="7" cy="7" r="4.5"/><path d="M10.5 10.5 14 14"/></svg>'
        f'<input type="search" data-find="{escape(target)}" data-find-item="{escape(item)}"{g} data-find-count="#{n}" '
        f'placeholder="{escape(hint)}" aria-label="{escape(hint)}"><span class="find__n" id="{n}"></span></label>')


templates.env.globals["finder"] = finder
templates.env.filters["md_plain"] = md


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
    """화면 밝기: 밝게 · 어둡게(설정 ui.theme). 브라우저 설정은 따르지 않는다.
    인쇄·PDF 화면(?print=1)은 늘 밝게: 종이엔 흰 바탕에 검은 글씨여야 하고, 브라우저가 배경을 안 찍으면 밝은 글씨가 안 보인다."""
    try:
        if request.query_params.get("print"):
            return "light"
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
templates.env.filters["josa"] = josa_attach   # {{ 이름|josa("은") }} → 「삼성전자는」


def _won(v) -> str:
    """원 → 「1.2조」「3,456억」(기업 분석 숫자)."""
    from app.services.company.fin import money
    return money(v)


templates.env.filters["won"] = _won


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
    # 날짜(2024-07-05·2024-07)를 먼저 2024.07 로 바꾼 뒤에 남은 「-」만 기간 사이 표시다
    t = re.sub(r"(\d{4})[.\-/](\d{1,2})(?:[.\-/]\d{1,2})?(?!\d)", lambda m: f"{m[1]}.{int(m[2]):02d}", t)
    t = re.sub(r"\s*[~∼–-]\s*", " ~ ", t)
    return t


templates.env.filters["short_period"] = short_period


def _local(s, fmt="%Y-%m-%d %H:%M"):
    from app.services.clock import local
    return local(s, fmt)


templates.env.filters["local"] = _local


def _when(s):
    from app.services.clock import when
    return when(s)


templates.env.filters["when"] = _when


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


templates.env.globals["busy"] = _busy
from app.services.company.swot import chips as _swot_chips   # noqa: E402
templates.env.globals["swot_chips"] = _swot_chips


def _report_sum(sw):
    """회사 목록 줄의 매출·영업이익률(기업 분석 숫자, AI 없음)."""
    if not sw or not sw.get("report_sources_json"):
        return None
    from app.services.company import fin, report
    return fin.summary((report.view_sources(sw) or {}).get("fin"))


templates.env.globals["report_sum"] = _report_sum   # 화면: 뒤에서 도는 AI 작업이면 버튼 대신 「하는 중」


def ledger_state(request) -> dict:
    """「장부 새로 정리」 버튼 하나(왼쪽 메뉴 아래)와 내 경험·이력서 항목 위 알림이 쓰는 장부 상태. AI 호출 없음."""
    cached = getattr(request.state, "ledger_state", None)
    if cached is not None:   # 메뉴 아래 버튼과 화면 위 알림이 한 화면에서 두 번 묻는다
        return cached
    out = {"busy": False, "stale": False, "rebuild": False, "pending": 0, "calls": 0}
    request.state.ledger_state = out
    try:
        from app.services.ledger import update as ledger
        from app.services.profile import resume
        conn = request.app.state.db
        w = getattr(request.app.state, "watcher", None)
        # /progress 와 같은 기준이어야 app.js 가 「하는 중」 표시가 끝난 걸 알아본다
        out["busy"] = _busy("resume") or ledger.PROGRESS["running"] or bool(w and w.ledger_status == "running")
        if not conn.execute("SELECT 1 FROM chunks LIMIT 1").fetchone():
            return out
        out["rebuild"] = resume.needs_rebuild(conn)
        out["pending"] = len({p["hash"] for p in ledger.pending_paragraphs(conn)}) if not out["rebuild"] else 0
        out["stale"] = resume.stale(conn)
        out["calls"] = resume.calls(conn) if out["stale"] else 0
    except Exception:
        pass
    return out


templates.env.globals["ledger_state"] = ledger_state

NAV = [
    {"path": "/home", "label": "한눈에", "screen": "T-00", "headline": "오늘 할 일을 모았어요"},
    {"path": "/", "label": "오늘의 공고", "screen": "T-02", "headline": "오늘 볼 공고를 모으고 있어요"},
    {"path": "/materials", "label": "내 자료", "screen": "T-01", "headline": "취업 폴더를 연결해 주세요", "sub": "폴더 안 파일은 읽기만 하고, 원본은 바꾸지 않아요"},
    {"path": "/experiences", "label": "내 경험", "screen": "T-01", "headline": "아직 정리된 경험이 없어요"},
    {"path": "/resume", "label": "이력서 항목", "screen": "T-01", "headline": "이력서 항목을 정리할 차례예요"},
    {"path": "/questions", "label": "답변할 질문", "screen": "T-04", "headline": "아직 답할 질문이 없어요"},
    {"path": "/applications", "label": "지원 현황", "screen": "T-07", "headline": "아직 지원한 곳이 없어요"},
    {"path": "/companies", "label": "회사 분석", "screen": "T-03", "headline": "아직 분석한 회사가 없어요"},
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





def _took(sec: int) -> str:
    """565 → 「9분 25초」, 3700 → 「1시간 1분」."""
    if sec < 60:
        return f"{max(1, sec)}초"
    if sec < 3600:
        return f"{sec // 60}분" + (f" {sec % 60}초" if sec % 60 else "")
    return f"{sec // 3600}시간" + (f" {sec % 3600 // 60}분" if sec % 3600 // 60 else "")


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
        left = max(0, p["total"] - p["done"])
        if p.get("parallel") and p.get("waves"):   # 장부는 여러 번을 동시에 부른다: 한 차례 시간 × 남은 차례 수
            per = (time.time() - p["started"]) / p["waves"]
            return round(per * -(-left // p["parallel"]))
        per = (time.time() - p["started"]) / p["done"]
        return round(per * left)

    if watch["status"] == "reading" and READ["total"]:
        jobs.append({"kind": "read", "short": "자료 읽는 중", "label": "폴더의 자료를 읽고 있어요", "done": READ["done"], "total": READ["total"],
                     "detail": READ["name"], "eta": eta(READ), "unit": "파일"})
    if LEDGER["running"] or watch.get("ledger") == "running":
        waited = round(time.time() - LEDGER["call_started"]) if LEDGER["running"] and LEDGER.get("call_started") else 0
        # 숫자는 AI 답이 하나 끝나야 올라가서, 그 사이에도 돌고 있다는 걸 기다린 시간으로 보여 준다
        detail = (f"AI 답 기다리는 중 · {_took(waited)} 지났어요 · 한 번에 보통 2~5분 걸려요" if waited >= 5 else "")
        jobs.append({"kind": "ledger", "short": "경험 장부 정리 중", "label": "AI가 경험 장부를 정리하고 있어요", "done": LEDGER["done"],
                     "total": LEDGER["total"], "detail": detail, "eta": eta(LEDGER), "unit": "번"})
    elif watch.get("ledger") == "waiting":
        jobs.append({"kind": "ledger", "short": "곧 경험 장부 정리", "label": "폴더가 잠잠해지면 경험 장부를 정리할게요", "done": 0, "total": 0,
                     "detail": "", "eta": None, "unit": ""})
    from app.services import jobs as bg
    for j in bg.visible():
        elapsed = round((j["finished"] or time.time()) - j["started"])
        if not j["done"]:
            if j["key"] == "resume" and any(x["kind"] == "ledger" for x in jobs):
                continue   # 「장부 새로 정리」는 장부 정리 줄(몇 번째/전체)로 이미 보이니 두 번 띄우지 않는다
            jobs.append({"kind": "job", "key": j["key"], "short": j["short"], "label": j["label"], "done": 0, "total": 0,
                         "detail": f"{_took(elapsed)} 지났어요" + (f" · {j['hint']}" if j["hint"] else ""),
                         "eta": None, "unit": ""})
        else:
            finished.append({"id": f"{j['key']}@{j['started']}", "key": j["key"], "ok": not j["error"], "text": j["error"] or j["message"] or "끝났어요."})
    return {"jobs": jobs, "finished": finished}
