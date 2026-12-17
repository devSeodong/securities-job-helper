"""경험 장부: 갱신 버튼, 경험 상세, 다른 값 고르기. (T-01 「내 경험」, 경험 상세)"""

from __future__ import annotations

import json

from fastapi import APIRouter, Form, Request
from fastapi.responses import JSONResponse, HTMLResponse, RedirectResponse

from app.routes.pages import NAV, nav_page, templates
from app.services.notion import export as notion
from app.services.ledger import category, digest, gaps
from app.services.ledger.update import experience_detail, ledger_view, resolve_conflict
from app.services.llm.providers import LLMError


router = APIRouter()


@router.get("/experiences/search", response_class=HTMLResponse)
def search_experiences(request: Request, q: str = ""):
    from app.services.ledger.search import search
    return templates.TemplateResponse(request, "experience_search.html", {
        "nav": NAV, "page": nav_page("/experiences"), "query": q[:300],
        "results": search(request.app.state.db, q),
    })


def _short(text: str, n: int) -> str:
    text = " ".join((text or "").split())
    return text if len(text) <= n else text[: n - 1].rstrip(" ,·;") + "…"


def metric_bits(text: str | None) -> list[str]:
    """숫자 칸을 ; · 줄바꿈으로 나눠 숫자가 든 조각만(괄호 설명은 뺌). 「피어 12개사」처럼 무엇의 숫자인지 남긴다."""
    import re
    out: list[str] = []
    for part in re.split(r"[;\n·•]|,\s|(?<=[다요])\.\s", text or ""):
        p = re.sub(r"\s*[(（][^)）]*[)）]", "", part).strip(" .,-")
        if not re.search(r"\d", p):
            continue
        p = _short(p, 30)
        if not any(p in o or o in p for o in out):
            out.append(p)
    return out


def table_rows(conn, exps: list[dict]) -> None:
    """장부 표 한 줄에 들어갈 짧은 글: 한 줄 요약과 숫자 성과 두 개만(긴 글은 상세 화면에). 소속은 묶인 이력서 줄에서."""
    from app.services.ledger.items import org_of
    orgs = org_of(conn)
    for e in exps:
        e["org"] = (orgs.get(e["id"]) or {}).get("org", "")
        dg = digest.get(conn, e["id"])
        d = (dg or {}).get("data") or {}
        role = digest.lines(e.get("role"), 1)
        e["brief"] = _short(d.get("one_line") or (role[0] if role else ""), 40)
        nums = []
        for x in d.get("numbers") or []:
            if not isinstance(x, dict):
                continue
            val = f"{x['before']} → {x['after']}" if x.get("before") and x.get("after") else (x.get("value") or "")
            if val:
                nums.append(_short(f"{x.get('label') or ''} {val}".strip(), 28))
        if not nums:
            nums = metric_bits(e.get("metrics") or e.get("result"))
        e["nums"], e["nums_more"] = nums[:2], max(0, len(nums) - 2)


def _orgs(exps: list[dict]) -> list[tuple[str, int]]:
    """소속 고르기 목록: 경험이 많은 소속부터."""
    from collections import Counter
    return Counter(e["org"] for e in exps if e.get("org")).most_common()


@router.get("/experiences", response_class=HTMLResponse)
def experiences_page(request: Request):
    """내 경험: 경험 카드, 자료마다 다른 값, 관심 직무별 더 필요한 경험."""
    conn = request.app.state.db
    from app.db.settings import get_setting
    flash, request.app.state.flash = request.app.state.flash, None
    lv = ledger_view(conn)
    table_rows(conn, lv["experiences"])
    return templates.TemplateResponse(request, "experiences.html", {
        "nav": NAV, "page": nav_page("/experiences"), "ledger": lv, "gaps": gaps.view(conn),
        "groups": category.grouped(lv["experiences"], category.records(conn, lv["experiences"])), "uncategorized": len(category.uncategorized(conn)),
        "orgs": _orgs(lv["experiences"]),
        "watch": request.app.state.watcher.state(), "open_questions": _eq_open(conn), "message": flash,
        "notion": {"page_url": get_setting(conn, "notion.page_url"), "last_export": get_setting(conn, "notion.last_export")},
    })


@router.post("/experiences/gaps/{job}")
def job_gaps(request: Request, job: str):
    """관심 직무 하나에 AI 1번. 뒤에서 돌려서 다른 화면으로 가도 계속된다."""
    from app.services import jobs as bg
    if job not in gaps.jobs(request.app.state.db):
        return RedirectResponse("/experiences", status_code=303)

    def work(conn):
        gaps.analyze(conn, job)
        return f"{job} 직무에 더 필요한 경험을 살펴봤어요."

    bg.start_for(request, f"gaps:{job}", f"AI가 {job} 직무에 더 필요한 경험을 살펴보고 있어요", work, short=f"{job} 살펴보는 중")
    return RedirectResponse(f"/experiences#gap-{job}", status_code=303)


@router.post("/experiences/categorize")
def categorize(request: Request):
    """분류가 없는 경험 카드에 장부 줄의 묶음(직장경력·동아리 …)으로 분류를 붙인다. AI 호출 없음."""
    from app.services.ledger import items as ledger_items
    conn = request.app.state.db
    n = ledger_items.sync_categories(conn)
    conn.commit()
    left = conn.execute("SELECT COUNT(*) FROM experiences WHERE category IS NULL AND status != 'removed'").fetchone()[0]
    request.app.state.flash = (f"경험 {n}개를 장부 묶음대로 나눴어요." if n else "") + (
        f" 아직 묶음이 없는 경험 {left}개는 이력서 항목에서 「장부 새로 정리」를 하면 나뉘어요." if left else "")
    return RedirectResponse("/experiences", status_code=303)


@router.post("/experiences/{exp_id}/org")
def change_org(request: Request, exp_id: int, pick: str = Form(""), text: str = Form("")):
    """소속: 장부의 경력·학교 줄을 고르거나(item:N) 직접 적는다(text). 「앱이 찾은 값」을 고르면 둘 다 비운다."""
    from app.services.ledger import items as ledger_items
    item = int(pick[5:]) if pick.startswith("item:") and pick[5:].isdigit() else None
    ledger_items.set_org(request.app.state.db, exp_id, item, text if pick == "text" else "")
    request.app.state.flash = "소속을 바꿨어요."
    return RedirectResponse(f"/experiences/{exp_id}", status_code=303)


@router.post("/experiences/{exp_id}/category")
def change_category(request: Request, exp_id: int, category: str = Form(...)):
    from app.services.ledger import category as cat
    try:
        cat.set_category(request.app.state.db, exp_id, category)
        request.app.state.flash = f"「{category}」로 옮겼어요."
    except ValueError:
        pass
    return RedirectResponse(f"/experiences/{exp_id}", status_code=303)


@router.post("/experiences/refresh")
def refresh(request: Request):
    """예전 「경험 장부 갱신」 주소. 이제 「장부 새로 정리」와 같은 일을 한다."""
    from app.routes.resume import start_build
    start_build(request)
    return RedirectResponse("/experiences", status_code=303)


@router.get("/experiences/gaps/{job}", response_class=HTMLResponse)
def gap_detail(request: Request, job: str):
    """직무 하나의 강점·더 필요한 경험 자세히. 목록 화면에는 키워드만 둔다."""
    g = gaps.detail(request.app.state.db, job)
    if g is None:
        return RedirectResponse("/experiences", status_code=303)
    flash, request.app.state.flash = request.app.state.flash, None
    return templates.TemplateResponse(request, "gap_detail.html",
                                      {"nav": NAV, "page": nav_page("/experiences"), "g": g, "message": flash})


@router.post("/experiences/digest")
def digest_all(request: Request):
    """모든 경험 카드 「한눈에」 요약(바뀐 카드만). 뒤에서 돌린다."""
    from app.services import jobs as bg
    from app.services.ledger import digest

    def work(conn):
        n = digest.make(conn)
        return f"경험 {n}개를 한눈에 정리했어요." if n else "새로 정리할 경험이 없어요."

    bg.start_for(request, "digest", "AI가 경험 카드를 한눈에 정리하고 있어요", work, hint="카드 8개에 30초쯤 걸려요",
                 short="경험 정리하는 중")
    return RedirectResponse("/experiences", status_code=303)


@router.post("/experiences/{exp_id}/digest")
def digest_one(request: Request, exp_id: int):
    from app.services import jobs as bg
    from app.services.ledger import digest

    def work(conn):
        digest.make(conn, [exp_id])
        return "이 경험을 한눈에 정리했어요."

    bg.start_for(request, f"digest:{exp_id}", "AI가 이 경험을 한눈에 정리하고 있어요", work, hint="보통 15~30초 걸려요",
                 short="경험 정리하는 중")
    return RedirectResponse(f"/experiences/{exp_id}", status_code=303)


@router.get("/experiences/{exp_id}", response_class=HTMLResponse)
def detail(request: Request, exp_id: int):
    from app.services.ledger import digest
    conn = request.app.state.db
    e = experience_detail(conn, exp_id)
    if e is None:
        return RedirectResponse("/experiences", status_code=303)
    files: dict[int, dict] = {}
    for s in e["sources"]:
        f = files.setdefault(s["file_id"], {"id": s["file_id"], "name": s["file"], "paras": []})
        f["paras"].append(s)
    files_list = sorted(files.values(), key=lambda f: -len(f["paras"]))
    top = max((len(f["paras"]) for f in files_list), default=1)
    for f in files_list:
        f["bar"] = max(4, round(100 * len(f["paras"]) / top))
    dg = digest.get(conn, exp_id)
    star = []
    for k in ("situation", "role", "action", "result"):
        items = (dg["data"].get(k) if dg else None) or digest.lines(e.get(k))
        star.append({"label": digest.LABELS[k], "items": items, "ai": bool(dg and dg["data"].get(k))})
    numbers = []
    if dg:
        for x in dg["data"].get("numbers", []):
            numbers.append(x | ({"cmp": digest.compare(x["before"], x["after"])} if x.get("before") else {}))
    from app.services.ledger import items as ledger_items
    faces = []
    for r in conn.execute("SELECT id, section, data_json, main FROM resume_items WHERE exp_id = ? AND source != 'hidden' "
                          "ORDER BY main DESC, id", (exp_id,)):
        data = json.loads(r["data_json"] or "{}")
        faces.append({"id": r["id"], "section": r["section"], "main": bool(r["main"]),
                      "name": next((v for v in data.values() if v), "")})
    need = next((x["need"] for x in ledger_items.one_sided(conn)["exps"] if x["id"] == exp_id), [])
    flash, request.app.state.flash = request.app.state.flash, None
    return templates.TemplateResponse(request, "experience.html", {
        "faces": faces, "need": need,
        "org": ledger_items.org_of(conn).get(exp_id), "org_choices": ledger_items.org_choices(conn),
        "nav": NAV, "page": nav_page("/experiences"), "e": e, "categories": category.CATEGORIES,
        "dg": dg, "star": star, "numbers": numbers, "files": files_list, "message": flash,
        "num_bits": [] if numbers else digest.number_bits(" ".join(filter(None, [e.get("metrics"), e.get("result")]))),
    })


@router.post("/experience-conflicts/{conflict_id}/resolve")
def resolve(request: Request, conflict_id: int, use_new: int = Form(...)):
    try:
        exp_id = resolve_conflict(request.app.state.db, conflict_id, bool(use_new))
    except KeyError:
        return RedirectResponse("/materials", status_code=303)
    return RedirectResponse(f"/experiences/{exp_id}", status_code=303)


@router.post("/experiences/export-notion")
def export_notion(request: Request):
    """F-28. 노션이 연결돼 있지 않아도 데이터 폴더 outputs/ 에 마크다운은 남긴다. 뒤에서 돌린다."""
    from app.routes.settings import refresher
    from app.services import jobs as bg
    paths = request.app.state.paths

    def work(conn):
        r = notion.export(conn, paths.outputs_dir, refresher=refresher(paths.data_dir))
        if r.notion_url:
            return f"경험 {r.count}개를 노션에 올렸어요."
        if r.error == "노션이 아직 연결되지 않았어요.":
            return (f"노션이 아직 연결되지 않아서 파일로만 저장했어요({r.markdown_path}). "
                    "설정에서 노션을 연결하면 바로 올릴 수 있어요.")
        return f"{r.error} 파일로는 저장해 뒀어요({r.markdown_path})."

    bg.start_for(request, "notion", "노션에 경험 카드를 올리고 있어요", work, hint="보통 10~30초 걸려요", short="노션에 올리는 중")
    return RedirectResponse("/experiences", status_code=303)


def _eq_open(conn) -> int:
    from app.routes.materials import eq_open
    return eq_open(conn)



@router.post("/experiences/{exp_id}/star")
def star(request: Request, exp_id: int, next: str = Form("")):
    """⭐ 켜고 끄기. 목록에서 거르고 앞에 보일 뿐, 문항별 추천·AI 초안엔 쓰지 않는다."""
    conn = request.app.state.db
    conn.execute("UPDATE experiences SET star = 1 - star WHERE id = ?", (exp_id,))
    conn.commit()
    if request.headers.get("X-SJH-Fetch"):   # 화면이 그 자리에서 바꾼다(다시 읽지 않음)
        r = conn.execute("SELECT star FROM experiences WHERE id = ?", (exp_id,)).fetchone()
        return JSONResponse({"star": bool(r and r["star"])})
    back = next if next.startswith("/experiences") else "/experiences"
    return RedirectResponse(back, status_code=303)
