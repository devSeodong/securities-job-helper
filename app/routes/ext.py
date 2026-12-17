"""F-16·F-23·F-07 크롬 확장 창구(`/ext/…`). 확장은 동생의 평소 크롬 옆 패널에서 돌고, 이 PC 안의 앱
(127.0.0.1)에만 말을 건다. 인터넷의 다른 서버는 거치지 않는다.

지키는 것
- 우리 확장(고정 ID)에서 온 요청만 받는다. 웹사이트가 몰래 부르지 못하게 `X-SJH: 1` 머리글을 요구해서
  브라우저가 사전 확인(preflight)을 하게 만들고, 그 확인은 우리 확장 출처에만 허락한다.
- 확장이 보내는 건 칸 이름표·종류와 이미 적힌 값. 비밀번호 값은 확장도 안 읽고 여기서도 비운다.
- 값(이름·연락처 …)은 AI 에 보내지 않는다. 짝 맞추기는 이름표만(`web.plan` → `forms.mapping`).
"""

from __future__ import annotations

import re
from datetime import datetime
from urllib.parse import urlsplit

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, Response

from app.db.settings import get_setting, set_setting
from app.services import jobs
from app.services.apply import formmap, web
from app.services.postings import store

EXT_ID = "heoofcichbdcangodhfcebppbjegoinh"     # manifest.json 의 key 에서 나온 ID
ORIGIN = f"chrome-extension://{EXT_ID}"
HOSTS = "apply.hosts"                          # 지원 사이트 주소(호스트) → 공고 id
SEEN = "ext.last_seen"

router = APIRouter(prefix="/ext")


def _cors(resp: Response) -> Response:
    resp.headers["Access-Control-Allow-Origin"] = ORIGIN
    resp.headers["Vary"] = "Origin"
    return resp


async def guard(request: Request, call_next):
    """`/ext/` 아래만 본다. 다른 화면은 그대로."""
    if not request.url.path.startswith("/ext/"):
        return await call_next(request)
    origin = request.headers.get("origin")
    if request.method == "OPTIONS":
        if origin != ORIGIN:
            return Response(status_code=403)
        return _cors(Response(status_code=204, headers={
            "Access-Control-Allow-Methods": "GET, POST",
            "Access-Control-Allow-Headers": "Content-Type, X-SJH",
            "Access-Control-Max-Age": "600"}))
    if (origin and origin != ORIGIN) or request.headers.get("x-sjh") != "1":
        return JSONResponse({"ok": False, "msg": "우리 확장에서 온 요청만 받아요."}, status_code=403)
    return _cors(await call_next(request))


def _host(url: str) -> str:
    try:
        return (urlsplit(url).hostname or "").lower().removeprefix("www.")
    except ValueError:
        return ""


def _label(p: dict) -> str:
    s = " ".join(x for x in (p.get("company"), p.get("title")) if x)
    if p.get("role"):
        s += f" · {p['role']}"
    return s or f"공고 {p['id']}"


def _match(conn, url: str) -> int | None:
    """보고 있는 탭 주소로 어느 공고 지원서인지 어림한다: 전에 고른 사이트 → 공고 주소·지원서 주소의 호스트."""
    host = _host(url)
    if not host:
        return None
    pid = (get_setting(conn, HOSTS) or {}).get(host)
    if pid and conn.execute("SELECT 1 FROM postings WHERE id = ?", (pid,)).fetchone():
        return pid
    for r in conn.execute("SELECT id, canonical_url FROM postings ORDER BY id DESC"):
        if _host(r["canonical_url"] or "") == host or _host(get_setting(conn, f"apply.url.{r['id']}") or "") == host:
            return r["id"]
    return None


@router.get("/hello")
def hello(request: Request, url: str = ""):
    conn = request.app.state.db
    set_setting(conn, SEEN, datetime.now().isoformat(timespec="seconds"))
    conn.commit()
    rows = conn.execute("SELECT id, company, title, role, deadline_at, status FROM postings "
                        "ORDER BY status IN ('submitted', 'result'), COALESCE(deadline_at, '9999'), id DESC").fetchall()
    postings = [{"id": r["id"], "label": _label(dict(r)), "deadline": (r["deadline_at"] or "")[:10]} for r in rows]
    from app.routes.pages import ui_theme
    return {"ok": True, "app": "securities-job-helper", "postings": postings, "match": _match(conn, url),
            "theme": ui_theme(request)}


def _public(r: dict) -> dict:
    f = r["f"]
    return {"sjh": f["sjh"], "label": f["label"], "type": f["type"], "tag": f["tag"], "kind": f["kind"], "name": f.get("name") or "",
            "section": f["section"], "row_no": f["row_no"], "required": f["required"],
            "status": r["status"], "why": r["why"], "key": r["key"], "key_label": r["key_label"], "target": r.get("target", ""),
            "value": r["value"] if r["status"] == "ready" else "", "search": f.get("search") or "",
            "combo": bool(f.get("combo")), "picker": bool(f.get("picker")), "hint": r.get("hint") or [], "choices": len(f.get("options") or []),
            # 줄 적기 덩어리의 구분 칸: 장부 줄마다 {sec, n, words, name}, 덩어리 안 저장 단추 표시
            "lines": r.get("entry") or [], "line_btn": r.get("entry_btn") or "", "line_gated": bool(r.get("entry_gated"))}


@router.post("/plan")
async def plan(request: Request):
    conn = request.app.state.db
    body = await request.json()
    pid, url = body.get("pid"), str(body.get("url") or "")
    if not isinstance(pid, int) or store.detail(conn, pid) is None:
        return JSONResponse({"ok": False, "msg": "어느 공고에 지원하는지 먼저 골라 주세요."}, status_code=400)
    fields = web.fields_from(body.get("fields") or [])
    if not fields:
        return {"ok": True, "rows": [], "msg": "이 화면에서 입력 칸을 찾지 못했어요. 지원서 쓰는 화면으로 가서 다시 읽어 주세요."}
    # AI 화면 지도: 패널이 보낸 화면 개요(값 없음)를 AI 가 한 번 읽는다. 같은 모양이면 기억한 답을 바로 쓴다.
    # 처음 보는 모양이면 AI 는 뒤에서 묻고(20~40초) 이번엔 규칙으로 바로 답한다(mapping): 패널이 잠시 뒤 다시 읽으면 지도가 들어간다
    fmap, mapping = None, False
    prep = formmap.prepare(conn, body.get("outline") or [], fields, _host(url)) if body.get("outline") else None
    if prep is not None:
        data = formmap.quick(conn, prep)   # 같은 모양, 또는 비슷한 화면 지도를 옮겨 남은 칸이 없으면 기다리지 않는다
        # 처음 보는 모양이어도 규칙만으로 다 됐거나(이미 다 적힘) 남은 게 동의 체크·파일뿐이면 AI 를 부르지도 기다리게 하지도 않는다
        if data is None and formmap.can_ask(conn) and web.ai_could_help(web.plan(conn, pid, fields, use_ai=False)):
            key = f"formmap:{prep.shape}"
            jobs.start(key, "AI 가 지원서 화면 지도 만들기", request.app.state.paths.db_path, lambda c: formmap.ask(c, prep) and None)
            data = formmap.cached(conn, prep)   # 테스트(SYNC)는 그 자리에서 끝난다
            mapping = data is None and jobs.running(key)
        fmap = formmap.interpret(conn, prep, data) if data else None
    rows = web.plan(conn, pid, fields, fmap=fmap)
    web.store_scan(pid, url, fields, rows)
    if host := _host(url):
        hosts = get_setting(conn, HOSTS) or {}
        hosts[host] = pid
        set_setting(conn, HOSTS, hosts)
        set_setting(conn, f"apply.url.{pid}", url)
        conn.commit()
    c = web.summary(rows)
    entry = web.entry_steps(rows)
    if entry:
        msg = "지원서를 시작하는 화면이에요. 동의·비밀번호는 직접, 이름·연락처는 앱이 넣어요."
    else:
        msg = f"칸 {len(rows)}개 중 {c['ready']}개를 내 자료로 채울 수 있어요."
        if c.get("none"):
            msg += f" 내 이력에 없는 묶음(대학원 같은) 칸 {c['none']}개는 건너뛰어요."
    # 자소서 문항은 대개 지원서 안쪽 화면에만 있다. 그 화면을 읽으면 따로 누르지 않아도 문항을 앱에 넣는다(이미 있는 문항은 그대로)
    added = web.import_essays(conn, pid, fields) if any(f.kind == "essay" for f in fields) else 0
    if added:
        msg += f" 자소서 문항 {added}개를 앱에 가져왔어요."
    return {"ok": True, "msg": msg, "rows": [_public(r) for r in rows], "summary": c, "entry": entry,
            "essays": sum(f.kind == "essay" for f in fields), "essays_added": added, "more": web.more_rows(conn, rows, fmap),
            "mapped": fmap is not None, "mapping": mapping,
            "open": f"/postings/{pid}" if added else None}


@router.post("/line")
async def line(request: Request):
    """줄 적기 덩어리 한 줄: 구분을 고른 뒤 그 덩어리 안에서 다시 읽은 칸을 장부 그 묶음 n 번째 줄 값으로."""
    conn = request.app.state.db
    body = await request.json()
    pid, e = body.get("pid"), body.get("line") or {}
    if not isinstance(pid, int) or store.detail(conn, pid) is None or not isinstance(e, dict):
        return JSONResponse({"ok": False, "msg": "어느 공고에 지원하는지 먼저 골라 주세요."}, status_code=400)
    fields = web.fields_from(body.get("fields") or [])
    rows = web.plan(conn, pid, fields, entry={"sec": e.get("sec"), "n": e.get("n"), "gate": body.get("gate")})
    return {"ok": True, "rows": [_public(r) for r in rows]}


@router.post("/gatepick")
async def gatepick(request: Request):
    """줄 적기 구분 보기 중 묶음 이름이 든 것이 여럿(대학교(2,3년)·대학교(4년))일 때 그 줄에 맞는 보기 하나."""
    conn = request.app.state.db
    body = await request.json()
    e = body.get("line") or {}
    opts = [str(o) for o in (body.get("options") or [])][:30]
    got = formmap.pick_gate(conn, str(e.get("sec") or ""), int(e.get("n") or 0), opts) if isinstance(e, dict) else None
    return {"ok": True, "pick": got}


@router.post("/typed")
async def typed(request: Request):
    """동생이 화면에 직접 적은 값(내 자료에 없던 칸)을 이름표 기준으로 기억한다. 자소서·민감한 칸은 안 남긴다."""
    conn = request.app.state.db
    body = await request.json()
    label, value = str(body.get("label") or ""), str(body.get("value") or "")
    if body.get("kind") == "essay" or body.get("type") in ("password", "file", "checkbox") or web.SENSITIVE_RE.search(label):
        return {"ok": True, "kept": False}
    # 이전 버전 패널의 자동 전송도 읽기 전용으로 처리한다.
    if body.get("confirmed") is not True:
        return {"ok": True, "kept": False, "needs_confirmation": True}
    # 이력서 항목 표의 그 칸에 넣는다(앱이 맞춘 칸 → 칸 name → 제목+이름표). 어디에도 안 맞으면 이름표로만 기억
    from app.services.profile import resume
    # 몇 번째 줄인지: 칸 name 의 번호(softwareSkill[2] → 3)가 먼저, 없으면 화면에서 센 같은 이름표 순번
    m = web.ROW_NAME_RE.match(str(body.get("name") or ""))
    nth = int(m.group(2)) + 1 if m else body.get("nth") if isinstance(body.get("nth"), int) and body.get("nth") > 0 else 1
    key = resume.r_key(str(body.get("key") or "")) or resume.key_for(
        str(body.get("name") or ""), label, str(body.get("section") or ""), nth)
    asked = web.ASKED.get(body.get("pid"), frozenset())
    if body.get("target"):
        rows = resume.items(conn)
        rows.asked = asked
        if body["target"] != resume.edit_target(rows, key):
            return JSONResponse({"ok": False, "msg": "장부 내용이 바뀌었어요. 화면을 다시 읽어 주세요."}, status_code=409)
    placed = resume.learn(conn, key, value, asked)
    before = (get_setting(conn, web.ANSWERS) or {}).get(web.norm_label(label))
    # 세 칸으로 나뉜 번호의 한 칸, 여러 칸이 같이 받은 이름표(「지원서 작성」)는 이름표로 남기지 않는다
    if not key and web.norm_label(label) not in web.SHARED.get(body.get("pid"), frozenset()):
        web.remember(conn, label, value)
    conn.commit()
    kept = placed or (get_setting(conn, web.ANSWERS) or {}).get(web.norm_label(label)) not in (None, before)
    if not placed and not key and len(label) <= 20 and web.norm_label(label) not in web.SHARED.get(body.get("pid"), frozenset()):
        _new_col(request, label, str(body.get("section") or ""), nth, value)
    return {"ok": True, "kept": kept, "key": key if placed else None}


def _new_col(request: Request, label: str, heading: str, nth: int, value: str) -> None:
    """표준표 어디에도 안 맞는 칸: 같은 뜻 칸이 있으면 그 칸, 없으면 이력서 항목에 새 칸을 만들어 넣는다(AI 1번, 뒤에서)."""
    from app.services import jobs
    from app.services.profile import custom, resume

    def work(c):
        hit = custom.place(c, label, heading)
        if not hit or not resume.learn(c, f"r.{hit[0]}.{nth}.{hit[1]}", value):
            return None
        c.commit()
        return f"지원서에 적은 「{label}」을 이력서 항목 「{hit[0]} · {hit[1]}」에 넣었어요."
    jobs.start(f"custom:{web.norm_label(label)}", "이력서 항목에 새 칸 맞추기", request.app.state.paths.db_path, work,
               short="새 칸 맞추기")


@router.post("/filled")
async def filled(request: Request):
    conn = request.app.state.db
    body = await request.json()
    pid = body.get("pid")
    if isinstance(pid, int):
        row = conn.execute("SELECT status FROM postings WHERE id = ?", (pid,)).fetchone()
        if row and row[0] in ("new", "interest"):
            store.set_status(conn, pid, "writing")
    return {"ok": True, "filled_in": 0}


@router.post("/essays")
async def essays(request: Request):
    conn = request.app.state.db
    body = await request.json()
    pid = body.get("pid")
    if not isinstance(pid, int) or store.detail(conn, pid) is None:
        return JSONResponse({"ok": False, "msg": "어느 공고인지 먼저 골라 주세요."}, status_code=400)
    n = web.import_essays(conn, pid, web.fields_from(body.get("fields") or []))
    if not n:
        return {"ok": True, "n": 0, "msg": "이 화면에서 새 자소서 문항을 찾지 못했어요."}
    return {"ok": True, "n": n, "msg": f"자소서 문항 {n}개를 앱에 가져왔어요.", "open": f"/postings/{pid}"}


TRANSPORT = None   # 테스트에서 가짜 이미지 서버를 꽂는다


def _ocr_page_images(conn, url: str, images: list, each: bool = False) -> list:
    """보고 있는 화면의 큰 이미지(공고 본문이 이미지인 채용 사이트가 많다)를 글자 인식.
    each 면 이미지마다 문단 목록(보낸 순서 그대로, 글 속 이미지 자리에 넣으려고)."""
    import httpx
    from app.routes.postings import _ocr
    from app.services.postings import fetch as fetch_mod
    if each:
        urls = [str(u) if str(u).startswith(("http://", "https://")) else "" for u in images or []]
    else:
        urls = list(dict.fromkeys(str(u) for u in images or [] if str(u).startswith(("http://", "https://"))))
    ocr = _ocr(conn) if any(urls) else None
    if not ocr:
        return [[] for _ in urls] if each else []
    with httpx.Client(timeout=20, follow_redirects=True, transport=TRANSPORT,
                      headers={"User-Agent": fetch_mod.UA, "Referer": url}) as c:
        if each:
            return [ps for ps in fetch_mod.ocr_each(c, urls, ocr)]
        return fetch_mod.ocr_images(c, urls, ocr)


def _norm(s: str) -> str:
    return re.sub(r"[\s·・()\[\]/_\-]+", "", s or "").lower()


def _on_page(p: dict, seen: str) -> bool:
    """저장해 둔 공고의 회사 이름이 지금 화면 글(`_norm(norm(글))`)에 나오는가. 회사 이름을 모르면 아니라고 본다."""
    from app.services.company.sources import norm
    name = _norm(norm(p.get("company") or ""))
    return len(name) >= 2 and name in seen


def _twin(conn, pid: int) -> int | None:
    """회사와 공고 이름이 같은 먼저 저장한 공고."""
    me = conn.execute("SELECT company, title FROM postings WHERE id = ?", (pid,)).fetchone()
    if not me or not _norm(me["company"]) or len(_norm(me["title"])) < 4:
        return None
    for r in conn.execute("SELECT id, company, title FROM postings WHERE id < ? ORDER BY id", (pid,)):
        if _norm(r["company"]) == _norm(me["company"]) and _norm(r["title"]) == _norm(me["title"]):
            return r["id"]
    return None


def _move_essays(conn, src: int, dst: int) -> int:
    """src 공고의 자소서 문항 중 dst 에 없는 것을 dst 로 옮겨 적는다(source=paste 라 카드를 다시 만들어도 남는다)."""
    have = {_norm(r[0]) for r in conn.execute("SELECT text FROM essay_questions WHERE posting_id = ?", (dst,))}
    n = conn.execute("SELECT COALESCE(MAX(no), 0) FROM essay_questions WHERE posting_id = ?", (dst,)).fetchone()[0]
    added = 0
    for r in conn.execute("SELECT text, char_limit FROM essay_questions WHERE posting_id = ? ORDER BY no", (src,)).fetchall():
        if _norm(r["text"]) in have:
            continue
        n += 1
        added += 1
        have.add(_norm(r["text"]))
        conn.execute("INSERT INTO essay_questions(posting_id, no, text, char_limit, source) VALUES (?, ?, ?, ?, 'paste')",
                     (dst, n, r["text"], r["char_limit"]))
    conn.commit()
    return added


@router.post("/posting")
async def posting(request: Request):
    """F-07 보고 있는 공고 저장. 공고 모음 사이트는 약관상 자동 수집을 안 하고, 동생이 연 한 건만 동생이 누를 때.
    화면 글 + 큰 이미지 글자 인식을 합친다. 이미 넣은 공고면 새로 읽은 글로 본문을 바꾸고 요건 카드를 다시 만든다."""
    from app.services.postings.fetch import FetchError, canonical
    from app.services.postings.store import MIN_PASTE
    conn = request.app.state.db
    body = await request.json()
    url, title, text = (str(body.get(k) or "") for k in ("url", "title", "text"))
    if not url.startswith(("http://", "https://")):
        return JSONResponse({"ok": False, "msg": "공고 화면이 아니에요. 공고를 연 다음 다시 눌러 주세요."}, status_code=400)
    # 지원서 안쪽 화면(자소서 문항 칸이 있는 화면)이면 새 공고로 만들지 않고, 저장해 둔 그 공고에 문항을 더한다.
    # 자소서 문항은 대개 「지원하기」를 누른 뒤에만 보여서 공고 화면만 읽어서는 못 가져온다
    fields = web.fields_from(body.get("fields") or [])
    # 동생이 패널에서 저장한 공고를 골랐는데 이 화면에 자소서 칸이 없으면 새 공고를 만들지 않고 알려 준다
    chosen = body.get("pid") if isinstance(body.get("pid"), int) and store.detail(conn, body.get("pid")) else None
    if chosen and not web.essays_from(fields):
        name = _label(dict(store.detail(conn, chosen)))
        return {"ok": False, "msg": f"이 화면에서 자소서 문항 칸을 못 찾았어요. 「{name}」의 문항이 보이는 지원서 화면에서 다시 눌러 주세요. "
                                    "문항을 직접 붙여 넣으려면 앱의 공고 화면에서 할 수 있어요.", "open": f"/postings/{chosen}"}
    # 동생이 패널에서 「공고로 저장」을 누르면(pid "new") 칸은 보지 않고 공고로 저장한다
    if web.essays_from(fields) and body.get("pid") != "new":
        pid = body.get("pid") if isinstance(body.get("pid"), int) and store.detail(conn, body.get("pid")) else None
        if not pid:
            # 앱이 짐작한 공고(지원 사이트 호스트·마지막 저장 공고)는 그 회사 이름이 이 화면에 나올 때만 쓴다.
            from app.services.company.sources import norm
            # 짐작만으로 붙이면 전혀 다른 회사 공고에 문항이 들어간다(다른 날 저장한 공고가 마지막 저장 공고로 남아 있을 때)
            seen = _norm(norm(f"{title}\n{text}"))
            for guess in (_match(conn, url), body.get("last")):
                if isinstance(guess, int) and (p := store.detail(conn, guess)) and _on_page(dict(p), seen):
                    pid = guess
                    break
        if not pid:
            return {"ok": False, "pick": True,
                    "msg": "자소서 칸이 있는 화면인데 어느 공고의 문항인지 모르겠어요. 아래에서 저장해 둔 공고를 고르거나, "
                           "이 화면이 공고라면 「공고로 저장」을 눌러 주세요."}
        n = web.import_essays(conn, pid, fields)
        if host := _host(url):   # 다음부터 이 지원 사이트는 이 공고로
            hosts = get_setting(conn, HOSTS) or {}
            hosts[host] = pid
            set_setting(conn, HOSTS, hosts)
            set_setting(conn, f"apply.url.{pid}", url)
            conn.commit()
        name = _label(dict(store.detail(conn, pid)))
        msg = (f"지원서 화면이라 새 공고로 만들지 않고 「{name}」에 자소서 문항 {n}개를 더했어요." if n
               else f"「{name}」에 이 화면의 자소서 문항이 이미 다 있어요.")
        return {"ok": True, "pid": pid, "essays": n, "msg": msg, "open": f"/postings/{pid}"}
    parts = _ocr_page_images(conn, url, body.get("images") or [])
    full = "\n".join(x for x in (title, text.strip()) if x)
    if parts:
        full = (full + "\n\n" + "\n\n".join(parts)).strip()
    top = conn.execute("SELECT COALESCE(MAX(id), 0) FROM postings").fetchone()[0]
    try:
        row = conn.execute("SELECT id, body_text FROM postings WHERE canonical_url = ?", (canonical(url),)).fetchone()
        if row and len(full) >= MIN_PASTE:
            pid = row["id"]
            # 이미지 글자가 새로 생겼거나 글이 확실히 늘었을 때만 본문을 바꾼다(제목 유무 같은 작은 차이로 AI 를 다시 부르지 않게)
            richer = bool(parts) or len(full) > len(row["body_text"] or "") + 100
            if richer and store.replace_body(conn, pid, full, bool(parts)):
                made = store.make_card(conn, pid)
                msg = ("이미 넣은 공고라 지금 화면 글" + ("과 이미지 글자" if parts else "") + "로 본문을 바꾸고 "
                       + ("요건 카드를 다시 만들었어요." if made else "요건 카드는 AI 연결 뒤 다시 만들 수 있어요."))
            else:
                msg = "이미 넣은 공고예요. 내용도 그대로예요."
        elif len(full) >= MIN_PASTE:
            pid, msg = store.add_posting(conn, url=url, text=full, ocr_used=bool(parts))
            if parts:
                msg += " 이미지 속 글자도 읽었어요."
        else:   # 글이 거의 없으면 주소로 읽어 글자 인식
            from app.routes.postings import _ocr
            pid, msg = store.add_posting(conn, url=url, ocr=_ocr(conn))
    except FetchError as e:
        return JSONResponse({"ok": False, "msg": str(e)}, status_code=400)
    if pid > top and (twin := _twin(conn, pid)):
        # 지원서 화면의 칸을 문항으로 못 알아봤어도, 요건 카드가 같은 회사·같은 공고 이름이면 같은 공고다.
        # 새로 만든 쪽의 문항을 먼저 저장한 공고로 옮기고 새 공고는 지운다(같은 공고가 둘 쌓이지 않게)
        n = _move_essays(conn, pid, twin)
        store.remove(conn, pid)
        pid = twin
        if host := _host(url):
            hosts = get_setting(conn, HOSTS) or {}
            hosts[host] = pid
            set_setting(conn, HOSTS, hosts)
            conn.commit()
        name = _label(dict(store.detail(conn, pid)))
        msg = (f"이미 저장한 「{name}」 공고라 새로 만들지 않고 자소서 문항 {n}개를 더했어요." if n
               else f"이미 저장한 「{name}」 공고예요. 새로 더할 자소서 문항은 없었어요.")
        return {"ok": True, "pid": pid, "essays": n, "msg": msg, "open": f"/postings/{pid}"}
    if not conn.execute("SELECT 1 FROM essay_questions WHERE posting_id = ?", (pid,)).fetchone():
        msg += " 자소서 문항은 아직 없어요. 「지원하기」를 눌러 문항이 보이는 화면에서 이 버튼을 한 번 더 누르면 이 공고에 문항을 더해요."
    return {"ok": True, "pid": pid, "msg": msg, "open": f"/postings/{pid}"}


SKELETON_DIR = "화면구조"


def mask_mine(conn, text: str) -> str:
    """화면 뼈대 글에서 내 값(이름·연락처·이메일·생년월일·주소 …)을 가린다. 확장이 이메일·긴 숫자는 먼저 가려 보낸다."""
    vals = set()
    for r in conn.execute("SELECT value, confirmed_value FROM profile_fields"):
        vals |= {str(v).strip() for v in (r["value"], r["confirmed_value"]) if v and len(str(v).strip()) >= 2}
    for v in sorted(vals, key=len, reverse=True):
        text = text.replace(v, "＊" * min(len(v), 6))
    return text


@router.post("/skeleton")
async def skeleton(request: Request):
    """「이 화면 구조 보내기」: 값을 뺀 화면 뼈대(프레임마다 하나)를 데이터 폴더 outputs/화면구조/ 에 남긴다.
    채우기가 잘 안 되는 사이트를 연습 지원서(tests/sites)로 만들 때 쓴다. 앱 밖으로 보내지 않는다."""
    conn = request.app.state.db
    body = await request.json()
    frames = [f for f in (body.get("frames") or []) if isinstance(f, dict) and isinstance(f.get("html"), str)][:12]
    if not frames:
        return JSONResponse({"ok": False, "msg": "화면을 읽지 못했어요. 지원서 화면에서 다시 눌러 주세요."}, status_code=400)
    frames.sort(key=lambda f: not f.get("top"))
    host = re.sub(r"[^0-9a-z.-]", "", _host(str(frames[0].get("url") or ""))) or "화면"
    out = request.app.state.paths.outputs_dir / SKELETON_DIR
    out.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    names = []
    for i, f in enumerate(frames):
        name = f"{host}_{stamp}" + (f"_틀{i}" if i else "") + ".html"
        head = f"<!-- 화면 구조: {str(f.get('url') or '')[:200]} · 값·개인 정보는 뺐어요 -->\n"
        (out / name).write_text(head + mask_mine(conn, f["html"][:3_000_000]), encoding="utf-8")
        names.append(name)
    return {"ok": True, "files": names, "dir": str(out),
            "msg": f"화면 구조 {len(names)}개를 저장했어요. 칸 값과 내 정보는 빼고, 데이터 폴더 outputs/화면구조 에 두었어요."}


def _parse_later(request: Request, sid: int) -> None:
    """저장한 수기의 자소서 문항·구성을 뒤에서 한 번 정리해 둔다(AI 1번, 본문이 그대로면 안 부름)."""
    from app.services import jobs, storyref
    jobs.start(f"story:{sid}", "AI가 합격 수기의 자소서 문항을 정리하고 있어요", request.app.state.paths.db_path,
               lambda c: f"합격 수기에서 자소서 문항 {len(storyref.parse(c, sid)['items'])}개를 찾았어요.",
               hint="보통 20~40초", short="수기 정리 중")


@router.post("/story")
async def story(request: Request):
    """F-30 보고 있는 합격 수기 글 한 건 저장. 카페를 앱이 돌아다니지 않고, 동생이 연 글을 동생이 누를 때만.
    확장이 동생 크롬 로그인 그대로 받은 첨부(base64)도 읽어 붙인다. append 면 방금 저장한 수기에 첨부만 더한다(PDF 탭)."""
    import base64
    from starlette.concurrency import run_in_threadpool
    from app.routes.postings import _ocr
    from app.services import stories
    conn = request.app.state.db
    body = await request.json()
    url, title, text = (str(body.get(k) or "") for k in ("url", "title", "text"))
    files = []
    for f in (body.get("files") or [])[: stories.MAX_FILES]:
        try:
            files.append((str(f.get("name") or "첨부"), base64.b64decode(str(f.get("data") or ""), validate=False)))
        except (ValueError, AttributeError):
            continue
    data_dir = request.app.state.paths.data_dir
    if body.get("append"):
        sid = body.get("sid") if isinstance(body.get("sid"), int) else stories.last_id(conn)
        if not sid or not files:
            return JSONResponse({"ok": False, "msg": "붙일 수기가 없어요. 수기 글에서 먼저 저장해 주세요."}, status_code=400)
        try:
            added, unread = await run_in_threadpool(stories.add_files, conn, data_dir, sid, files, _ocr(conn))
        except KeyError:
            return JSONResponse({"ok": False, "msg": "그 수기를 찾지 못했어요."}, status_code=400)
        conn.commit()
        if added:
            _parse_later(request, sid)
        title = stories.get(conn, sid)["title"]
        msg = (f"「{title[:30]}」 수기에 첨부를 붙였어요." if added else
               "첨부는 저장했지만 글자를 읽지 못했어요." if unread else "이미 붙인 첨부예요.")
        return {"ok": True, "sid": sid, "msg": msg, "open": f"/stories/{sid}"}
    if not url.startswith(("http://", "https://")):
        return JSONResponse({"ok": False, "msg": "수기 글이 열린 탭에서 눌러 주세요."}, status_code=400)
    parts = await run_in_threadpool(_ocr_page_images, conn, url, body.get("images") or [], True)
    try:
        sid, msg = await run_in_threadpool(stories.save, conn, data_dir, url, title, text, parts, files, _ocr(conn))
    except ValueError as e:
        return JSONResponse({"ok": False, "msg": str(e)}, status_code=400)
    _parse_later(request, sid)
    if body.get("failed"):
        msg += f" 받지 못한 첨부 {int(body['failed'])}개는 첨부를 크롬에서 열고(PDF 탭) 이 버튼을 한 번 더 누르면 붙여요."
    return {"ok": True, "sid": sid, "msg": msg, "open": f"/stories/{sid}"}
