"""T-02 오늘의 공고(목록·직접 추가), T-03 공고 상세(요건 카드·자소서 문항)."""

from __future__ import annotations

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from starlette.concurrency import run_in_threadpool

from app.services import jobs as bg

from app.routes.pages import NAV, nav_page, templates
from app.services.ingest.ocr import CachedOcr, get_engine
from app.services.llm.providers import LLMError
from app.services.postings import draft, essays, store
from app.services.review import panel, quick
from app.services.postings.fetch import FetchError

router = APIRouter()


def _ocr(conn):
    engine, _why = get_engine()
    return CachedOcr(engine, conn) if engine else None


def _flash(request: Request):
    msg = getattr(request.app.state, "flash", None)
    request.app.state.flash = None
    return msg


@router.get("/", response_class=HTMLResponse)
def postings_page(request: Request):
    conn = request.app.state.db
    v = store.list_view(conn)
    page = dict(nav_page("/"))
    if not v["postings"]:
        page["headline"] = "공고를 추가해 주세요"
        page["sub"] = "채용 공고 주소를 넣거나 본문을 붙여 넣으면 요건 카드로 정리해 드려요"
    elif v["urgent"]:
        page["headline"] = f"일주일 안에 마감되는 공고가 {v['urgent']}개 있어요"
    else:
        page["headline"] = f"지켜보는 공고가 {len(v['postings'])}개 있어요"
    from app.services.postings import collect
    found = {"n": collect.new_count(conn), "set": bool(collect.pages(conn) or collect.view(conn)["has_key"])}
    return templates.TemplateResponse(request, "postings.html",
                                      {"nav": NAV, "page": page, "v": v, "found": found, "message": _flash(request)})


@router.post("/postings")
async def add(request: Request, url: str = Form(""), text: str = Form("")):
    conn = request.app.state.db
    try:
        pid, msg = await run_in_threadpool(store.add_posting, conn, url, text, _ocr(conn))
    except FetchError as e:
        request.app.state.flash = str(e)
        return RedirectResponse("/", status_code=303)
    request.app.state.flash = msg
    return RedirectResponse(f"/postings/{pid}", status_code=303)


@router.get("/postings/{pid}", response_class=HTMLResponse)
def detail_page(request: Request, pid: int):
    p = store.detail(request.app.state.db, pid)
    if p is None:
        return RedirectResponse("/", status_code=303)
    page = dict(nav_page("/"))
    if p["card"]:
        page["headline"] = f"{p['company'] or '이 공고'} 공고를 요건 카드로 정리했어요"
    else:
        page["headline"] = "요건 카드를 아직 만들지 못했어요"
    from app.services.company import swot
    sw = swot.find(request.app.state.db, p["company"]) if p["company"] else None
    return templates.TemplateResponse(request, "posting.html",
                                      {"nav": NAV, "page": page, "p": p, "message": _flash(request), "sw": sw})


@router.post("/postings/{pid}/refresh")
def refresh(request: Request, pid: int):
    """공고 다시 읽기 + 요건 카드. 뒤에서 돌린다."""
    # 글자 인식 캐시는 뒤에서 도는 작업 자신의 연결로 쓴다(화면 연결로 쓰면 서로 잠가 「database is locked」)
    bg.start_for(request, f"posting:{pid}", "공고를 다시 읽고 요건 카드를 정리하고 있어요",
                 lambda conn: store.refresh(conn, pid, _ocr(conn)), hint="보통 20초~1분 걸려요", short="공고 확인하는 중")
    return RedirectResponse(f"/postings/{pid}", status_code=303)


@router.post("/postings/{pid}/card")
async def edit_card(request: Request, pid: int):
    """요건 카드 직접 고치기(공고에서 빠진 전형 절차·자격 같은 것)."""
    form = dict(await request.form())
    try:
        request.app.state.flash = store.edit_card(request.app.state.db, pid, form)
    except KeyError:
        return RedirectResponse("/", status_code=303)
    return RedirectResponse(f"/postings/{pid}#card", status_code=303)


@router.post("/postings/{pid}/role")
def choose_role(request: Request, pid: int, role: str = Form("")):
    try:
        request.app.state.flash = store.set_role(request.app.state.db, pid, role.strip())
    except ValueError:
        request.app.state.flash = "그 직무를 공고에서 찾지 못했어요. 공고를 다시 확인해 주세요."
    return RedirectResponse(f"/postings/{pid}", status_code=303)


@router.post("/postings/{pid}/status")
def status(request: Request, pid: int, status: str = Form(...)):
    try:
        store.set_status(request.app.state.db, pid, status)
        request.app.state.flash = f"「{store.STATUS_LABEL[status]}」으로 바꿨어요."
    except ValueError:
        pass
    return RedirectResponse(f"/postings/{pid}", status_code=303)


@router.post("/postings/{pid}/seen-change")
def seen_change(request: Request, pid: int):
    """「공고 내용이 바뀌었어요」를 확인했으면 알림을 내린다(다시 바뀌면 또 뜬다)."""
    conn = request.app.state.db
    conn.execute("UPDATE postings SET changed_at = NULL WHERE id = ?", (pid,))
    conn.commit()
    return RedirectResponse(f"/postings/{pid}", status_code=303)


@router.post("/postings/{pid}/delete")
def delete(request: Request, pid: int):
    store.remove(request.app.state.db, pid)
    request.app.state.flash = "공고를 목록에서 지웠어요."
    return RedirectResponse("/", status_code=303)


@router.post("/postings/{pid}/essays")
def add_essays(request: Request, pid: int, text: str = Form("")):
    try:
        n = store.add_essays(request.app.state.db, pid, text)
        request.app.state.flash = f"자소서 문항 {n}개를 더했어요." if n else "이미 있는 문항이에요. 글자 수만 맞췄어요."
    except KeyError:
        return RedirectResponse("/", status_code=303)
    except ValueError as e:
        request.app.state.flash = str(e)
    return RedirectResponse(f"/postings/{pid}", status_code=303)


@router.post("/postings/{pid}/rules")
def posting_rules(request: Request, pid: int, rules: str = Form("")):
    conn = request.app.state.db
    conn.execute("UPDATE postings SET essay_rules = ? WHERE id = ?", (rules.strip() or None, pid))
    conn.commit()
    request.app.state.flash = "이 공고의 자소서 규칙을 저장했어요."
    return RedirectResponse(f"/postings/{pid}#rules", status_code=303)


@router.post("/postings/{pid}/essays/{qid}/delete")
def delete_essay(request: Request, pid: int, qid: int):
    ok = store.remove_essay(request.app.state.db, pid, qid)
    request.app.state.flash = "문항을 지웠어요." if ok else "답을 쓰기 시작한 문항이라 지우지 않았어요."
    return RedirectResponse(f"/postings/{pid}", status_code=303)


@router.get("/postings/{pid}/essays/{qid}", response_class=HTMLResponse)
def essay_page(request: Request, pid: int, qid: int):
    try:
        v = essays.editor(request.app.state.db, pid, qid)
        v["review"] = quick.latest(request.app.state.db, qid)
        v["panel"] = panel.latest_for(request.app.state.db, qid)
        v["flow"] = essays.flow(v, v["q"].get("char_limit"))
        from app.services.review import panel as _panel
        v["panel_size"] = _panel.size_of(request.app.state.db)
    except KeyError:
        return RedirectResponse(f"/postings/{pid}", status_code=303)
    page = dict(nav_page("/"))
    cur = v["current"]
    page["headline"] = (f"{v['q']['no']}번 문항은 {cur['restored_from']}번째 버전을 다시 불러온 글이에요"
                        if cur and cur.get("restored_from") and not (cur.get("notes") or {}).get("edited") else
                        f"{v['q']['no']}번 문항을 {cur['version']}번째 버전까지 썼어요" if cur
                        else f"{v['q']['no']}번 문항을 쓰기 시작해요")
    return templates.TemplateResponse(request, "essay.html",
                                      {"nav": NAV, "page": page, "v": v, "message": _flash(request)})


@router.post("/postings/{pid}/essays/{qid}/save")
async def essay_save(request: Request, pid: int, qid: int):
    form = await request.form()
    ids = [int(x) for x in form.getlist("exp") if str(x).isdigit()]
    try:
        src = str(form.get("restored_from") or "")          # 「다시 불러오기」로 넣은 옛 버전을 저장할 때
        notes = None
        if src.isdigit():
            try:
                same = essays.version_of(request.app.state.db, pid, qid, int(src))["text"].strip() == str(form.get("text", "")).replace("\r\n", "\n").strip()
                notes = {"restored_from": int(src)} if same else {"restored_from": int(src), "edited": True}
            except KeyError:
                pass
        ver, new = essays.save(request.app.state.db, pid, qid, str(form.get("text", "")), ids, notes=notes)
        request.app.state.flash = ((f"불러온 {src}번째 글을 {ver}번째 버전으로 저장했어요." if notes else f"{ver}번째 버전으로 저장했어요.")
                                   if new else "바뀐 내용이 없어서 그대로 뒀어요.")
    except KeyError:
        return RedirectResponse(f"/postings/{pid}", status_code=303)
    except ValueError as e:
        request.app.state.flash = str(e)
    return RedirectResponse(f"/postings/{pid}/essays/{qid}", status_code=303)


@router.post("/postings/{pid}/essays/{qid}/done")
def essay_done(request: Request, pid: int, qid: int, on: str = Form(""), exp: list[str] = Form([]),
               text: str | None = Form(None)):
    """「이 문항 마무리했어요」 체크·풀기. 적고 저장 안 한 글은 먼저 새 버전으로 저장하고 그 버전으로 마무리."""
    conn = request.app.state.db
    try:
        essays.keep_typed(conn, pid, qid, text, exp)
        essays.set_done(conn, pid, qid, bool(on))
    except KeyError:
        return RedirectResponse(f"/postings/{pid}", status_code=303)
    request.app.state.flash = "이 문항을 마무리로 체크했어요." if on else "마무리 체크를 풀었어요."
    return RedirectResponse(f"/postings/{pid}/essays/{qid}#others", status_code=303)


@router.get("/postings/{pid}/essays/{qid}/versions/{ver}")
def essay_version(request: Request, pid: int, qid: int, ver: int):
    """「다시 불러오기」가 답 칸에 넣을 옛 버전 글. 저장하지 않는다."""
    from fastapi.responses import JSONResponse
    try:
        return JSONResponse(essays.version_of(request.app.state.db, pid, qid, ver))
    except KeyError:
        return JSONResponse({"error": "그 버전이 없어요."}, status_code=404)


@router.get("/postings/{pid}/preview", response_class=HTMLResponse)
def preview_page(request: Request, pid: int):
    v = essays.preview(request.app.state.db, pid)
    if v is None:
        return RedirectResponse("/", status_code=303)
    page = dict(nav_page("/"))
    n = len(v["questions"])
    if not n:
        page["headline"] = "이 공고에는 아직 자소서 문항이 없어요"
    elif v["written"] < n:
        page["headline"] = f"문항 {n}개 중 {v['written']}개를 썼어요"
    elif v["over"]:
        page["headline"] = f"모두 썼는데, 글자 수를 넘은 문항이 {v['over']}개 있어요"
    else:
        page["headline"] = f"문항 {n}개를 모두 썼어요"
    return templates.TemplateResponse(request, "essay_preview.html", {"nav": NAV, "page": page, "v": v})


@router.get("/postings/{pid}/essays/{qid}/diff", response_class=HTMLResponse)
def essay_diff(request: Request, pid: int, qid: int, a: int, b: int):
    try:
        d = essays.diff(request.app.state.db, pid, qid, a, b)
    except KeyError:
        return HTMLResponse('<p class="muted">비교할 버전을 찾지 못했어요.</p>', status_code=404)
    return templates.TemplateResponse(request, "essay_diff.html", {"d": d, "pid": pid, "qid": qid})


@router.post("/postings/{pid}/plan")
def essay_plan(request: Request, pid: int):
    def work(conn):
        out = draft.plan(conn, pid)
        return f"문항 {len(out)}개에 쓸 경험을 나눴어요." if out else "나눌 문항이 없어요."

    bg.start_for(request, f"plan:{pid}", "AI가 문항별로 쓸 경험을 나누고 있어요", work, short="경험 나누는 중")
    return RedirectResponse(f"/postings/{pid}", status_code=303)


@router.post("/postings/{pid}/essays/{qid}/swot")
def essay_swot(request: Request, pid: int, qid: int, on: str = Form("")):
    """이 문항 초안·검토에 회사 분석을 넣을지."""
    conn = request.app.state.db
    conn.execute("UPDATE essay_questions SET use_swot = ? WHERE id = ? AND posting_id = ?", (1 if on else 0, qid, pid))
    conn.commit()
    request.app.state.flash = "이 문항은 회사 분석을 참고해서 써요." if on else "이 문항은 회사 분석 없이 써요."
    return RedirectResponse(f"/postings/{pid}/essays/{qid}#swot", status_code=303)


@router.post("/postings/{pid}/essays/{qid}/report")
def essay_report(request: Request, pid: int, qid: int, on: str = Form("")):
    """이 문항 초안·검토에 기업 분석(숫자·사업·딜)을 넣을지."""
    conn = request.app.state.db
    conn.execute("UPDATE essay_questions SET use_report = ? WHERE id = ? AND posting_id = ?", (1 if on else 0, qid, pid))
    conn.commit()
    request.app.state.flash = "이 문항은 기업 분석을 참고해서 써요." if on else "이 문항은 기업 분석 없이 써요."
    return RedirectResponse(f"/postings/{pid}/essays/{qid}#report", status_code=303)


@router.post("/postings/{pid}/essays/{qid}/stories")
def essay_stories(request: Request, pid: int, qid: int, on: str = Form("")):
    """이 문항 초안·검토에 합격 수기의 구성·강조점을 넣을지."""
    conn = request.app.state.db
    conn.execute("UPDATE essay_questions SET use_stories = ? WHERE id = ? AND posting_id = ?", (1 if on else 0, qid, pid))
    conn.commit()
    request.app.state.flash = "이 문항은 합격 수기 구성을 참고해서 써요." if on else "이 문항은 합격 수기 없이 써요."
    return RedirectResponse(f"/postings/{pid}/essays/{qid}#stories", status_code=303)


@router.post("/postings/{pid}/essays/{qid}/feedback")
def essay_feedback(request: Request, pid: int, qid: int, quote: str = Form(""), note: str = Form(""),
                   text: str | None = Form(None)):
    """답에서 드래그한 구절에 피드백 달기. 적고 저장 안 한 글은 먼저 새 버전으로."""
    conn = request.app.state.db
    vs = essays.versions(conn, qid)
    essays.keep_typed(conn, pid, qid, text, [str(i) for i in (vs[0]["experience_ids"] if vs else [])])   # 쓸 경험 체크는 그대로
    try:
        draft.add_feedback(conn, qid, quote, note)
        request.app.state.flash = "피드백을 달았어요. 「AI 초안 다시 쓰기」를 누르면 그 구절만 고쳐요."
    except ValueError as e:
        request.app.state.flash = str(e)
    return RedirectResponse(f"/postings/{pid}/essays/{qid}#fb", status_code=303)


@router.post("/postings/{pid}/essays/{qid}/feedback/{fid}/delete")
def essay_feedback_delete(request: Request, pid: int, qid: int, fid: int):
    conn = request.app.state.db
    conn.execute("DELETE FROM essay_feedback WHERE id = ? AND essay_question_id = ? AND status = 'open'", (fid, qid))
    conn.commit()
    return RedirectResponse(f"/postings/{pid}/essays/{qid}#fb", status_code=303)


@router.post("/postings/{pid}/essays/{qid}/draft")
def essay_draft(request: Request, pid: int, qid: int, exp: list[str] = Form([]), text: str | None = Form(None)):
    essays.keep_typed(request.app.state.db, pid, qid, text, exp)
    picked = [int(x) for x in exp if str(x).isdigit()]   # 「쓸 경험」에서 체크한 경험
    bg.start_for(request, f"draft:{pid}:{qid}", "AI가 자소서 초안을 쓰고 있어요",
                 lambda conn: _draft_message(draft.write_draft(conn, pid, qid, exp_ids=picked)), hint="보통 30초~1분 걸려요", short="초안 쓰는 중")
    return RedirectResponse(f"/postings/{pid}/essays/{qid}", status_code=303)


def _draft_message(r: dict) -> str:
    if not r["new"]:
        msg = "자료가 그대로라 초안도 그대로예요."
    else:
        msg = f"AI 초안을 {r['version']}번째 버전으로 썼어요."
        if r["gaps"]:
            msg += f" 자료에 없는 내용 {r['gaps']}개는 빈 자리로 두고 질문을 만들었어요."
        if r["flagged"]:
            msg += f" 근거가 약한 문장 {r['flagged']}개에 표시했어요."
    for d in r.get("dropped") or []:
        msg += f" 「{d['title']}」은 {d['no']}번 문항에 썼던 경험이라 빼고 썼어요."
    if r.get("feedback"):
        msg += f" 피드백 {r['feedback']}개를 반영했어요."
    if r.get("missed"):
        msg += f" 「{'」「'.join(r['missed'])}」은 글에 못 넣었어요. 한 번 더 쓰거나 직접 넣어 주세요."
    return msg


@router.post("/postings/{pid}/essays/{qid}/fit")
def essay_fit(request: Request, pid: int, qid: int, text: str | None = Form(None), exp: list[str] = Form([])):
    """글자 수 제한을 넘은 답을 AI 1번으로 줄여 새 버전으로. 뒤에서 돌린다. 적고 저장 안 한 글도 먼저 저장."""
    from app.services.postings import fit
    essays.keep_typed(request.app.state.db, pid, qid, text, exp)

    def work(conn):
        r = fit.fit(conn, pid, qid)
        if not r["limit"] or r["before"] <= r["limit"]:
            return "글자 수가 이미 제한 안이에요."
        msg = f"{r['before']:,}자를 {r['after']:,}자로 줄여 {r['version']}번째 버전으로 저장했어요."
        if r["after"] > r["limit"]:
            msg += f" 아직 {r['after'] - r['limit']:,}자 넘어요. 한 번 더 누르거나 직접 줄여 주세요."
        return msg

    bg.start_for(request, f"fit:{pid}:{qid}", "AI가 글자 수에 맞게 줄이고 있어요", work, hint="보통 10~30초 걸려요", short="글자 수 맞추는 중")
    return RedirectResponse(f"/postings/{pid}/essays/{qid}", status_code=303)


@router.post("/postings/{pid}/essays/{qid}/review")
def essay_review(request: Request, pid: int, qid: int, text: str | None = Form(None), exp: list[str] = Form([])):
    essays.keep_typed(request.app.state.db, pid, qid, text, exp)
    def work(conn):
        r = quick.run(conn, pid, qid)
        return "빠른 검토를 마쳤어요." if r["new"] else "글이 그대로라 지난 검토를 보여 드려요."

    bg.start_for(request, f"review:{pid}:{qid}", "AI가 자소서를 빠르게 검토하고 있어요", work, short="빠른 검토 중")
    return RedirectResponse(f"/postings/{pid}/essays/{qid}#review", status_code=303)


@router.get("/postings/{pid}/essays/{qid}/review", response_class=HTMLResponse)
def essay_review_page(request: Request, pid: int, qid: int):
    """빠른 검토 상세: 자소서 화면 검토 카드엔 총평·점수만 두고 고칠 곳·꼬리 질문은 여기서."""
    conn = request.app.state.db
    try:
        v = essays.editor(conn, pid, qid)
    except KeyError:
        return RedirectResponse(f"/postings/{pid}", status_code=303)
    rv = quick.latest(conn, qid)
    if rv is None:
        return RedirectResponse(f"/postings/{pid}/essays/{qid}#review", status_code=303)
    page = dict(nav_page("/"))
    left = [i for i in rv["issues"] if i["status"] != "resolved"]
    page["headline"] = f"고칠 곳이 {len(left)}개 있어요" if left else "고칠 곳을 모두 정리했어요"
    return templates.TemplateResponse(request, "quick_review.html",
                                      {"nav": NAV, "page": page, "v": v, "rv": rv, "message": _flash(request)})


@router.post("/postings/{pid}/essays/{qid}/issues/{iid}/answer")
def essay_issue_answer(request: Request, pid: int, qid: int, iid: int, text: str = Form("")):
    """빠른 검토 「알려 주고 고치기」: 답은 장부(질문)에 넣고, 그 사실로 이 지적의 고친 문장을 받는다(AI 1번)."""
    conn = request.app.state.db
    providers = getattr(request.app.state, "llm_providers", None) or panel.connected(conn)
    row = conn.execute("SELECT review_id FROM review_issues WHERE id = ?", (iid,)).fetchone()
    try:
        if row is None:
            raise KeyError(iid)
        ok = panel.answer_issue(conn, row[0], iid, text, providers)
        request.app.state.flash = ("알려 준 내용으로 고친 문장을 만들었어요. 보고 넣어 주세요." if ok
                                   else "알려 준 내용은 경험에 넣었어요. 다음 초안과 검토에 써요.")
    except (KeyError, StopIteration):
        pass
    except (ValueError, LLMError) as e:
        request.app.state.flash = str(e)
    return RedirectResponse(f"/postings/{pid}/essays/{qid}/review#issue-{iid}", status_code=303)


@router.post("/postings/{pid}/essays/{qid}/issues/{iid}/apply")
def essay_apply_fix(request: Request, pid: int, qid: int, iid: int):
    try:
        ver = quick.apply_fix(request.app.state.db, pid, qid, iid)
        request.app.state.flash = f"고친 문장을 넣어 {ver}번째 버전으로 저장했어요."
    except KeyError:
        pass
    except ValueError as e:
        request.app.state.flash = str(e)
    return RedirectResponse(f"/postings/{pid}/essays/{qid}/review", status_code=303)
