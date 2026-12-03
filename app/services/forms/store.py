"""F-14 양식 채우기(T-06): 올리기 → 칸 찾기·짝 맞추기 → 작성본 만들기 → 검사.

- 올린 파일은 데이터 폴더 forms/ 에 사본으로 두고, 작성본은 outputs/지원서/ 에 새 파일로 쓴다(원본은 그대로).
- 내 자료에 없는 칸은 비워 두고 멈춘 칸으로 보여 준다. 동생이 직접 넣으면 다음 작성본에 들어간다.
- 검사: 글자 수 초과, 필수 칸 빔, 작성본을 다시 읽어 넣은 글이 다 들어갔는지(잘림).
"""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from datetime import datetime
from pathlib import Path

from app.services.josa import attach
from app.services.forms import doc, mapping
from app.services.forms.doc import FormError, FormField

GROUPS = ("기본 정보·학력", "사진·서명", "자격·어학", "병역사항", "기타")
IMAGE_KEYS = {"photo": "profile.photo", "sign": "profile.sign"}   # 설정에 올린 증명사진·서명 이미지 경로


def image_path(conn, kind: str) -> Path | None:
    from app.db.settings import get_setting
    v = get_setting(conn, IMAGE_KEYS[kind], "") or ""
    return Path(v) if v and Path(v).exists() else None


def save_image(conn, data_dir: Path, kind: str, filename: str, data: bytes) -> Path:
    """증명사진·서명은 데이터 폴더 profile/ 에만 둔다. AI 로는 보내지 않는다."""
    from app.db.settings import set_setting
    ext = Path(filename).suffix.lower()
    if ext not in (".jpg", ".jpeg", ".png") or not data:
        raise FormError("JPG나 PNG 이미지를 올려 주세요.")
    folder = data_dir / "profile"
    folder.mkdir(parents=True, exist_ok=True)
    for old in folder.glob(f"{kind}.*"):
        old.unlink(missing_ok=True)
    path = folder / f"{kind}{ext}"
    path.write_bytes(data)
    set_setting(conn, IMAGE_KEYS[kind], str(path))
    conn.commit()
    return path
BASIC = {"name", "name_hanja", "name_en", "birth", "phone", "email", "address", "high_school", "school", "major",
         "admission", "graduation", "grad_status", "gpa"}


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _safe(s: str) -> str:
    return re.sub(r'[\\/:*?"<>|\s]+', "_", s).strip("_")[:40] or "양식"


def add_form(conn: sqlite3.Connection, data_dir: Path, pid: int, filename: str, data: bytes, provider=None) -> int:
    ext = Path(filename).suffix.lower()
    fmt = doc.detect_format(Path(filename))
    h = hashlib.sha256(data).hexdigest()
    old = conn.execute("SELECT id FROM forms WHERE posting_id = ? AND form_hash = ?", (pid, h)).fetchone()
    if old:
        return old["id"]
    folder = data_dir / "forms"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{pid}_{h[:10]}{ext}"
    path.write_bytes(data)
    if fmt == "hwp":   # F-15: HWPX 로 바꿔서 같은 방식으로 채운다. 원본 HWP 사본도 남긴다
        from app.services.forms import hwp
        conv = path.with_suffix(".hwpx")
        hwp.to_hwpx(path, conv)
        path, fmt = conv, "hwpx"
    fields = doc.read_fields(path)
    if not fields:
        path.unlink(missing_ok=True)
        raise FormError("양식에서 채울 칸을 찾지 못했어요. 표로 된 지원서 양식인지 확인해 주세요.")
    m = plan_keys(conn, pid, fields, provider)
    fid = conn.execute(
        "INSERT INTO forms(posting_id, file_path, format, form_hash, mapping_json, fields_json, name, created_at)"
        " VALUES (?,?,?,?,?,?,?,?)",
        (pid, str(path), fmt, h, json.dumps(m), json.dumps([f.to_dict() for f in fields], ensure_ascii=False),
         Path(filename).name, _now())).lastrowid
    conn.commit()
    return fid


_PERIOD = re.compile(r"기간$")


def _web_fields(fields: list[FormField]):
    """문서 양식 칸 → 웹 지원서 칸 모양. 짝 맞추기를 웹 지원서와 같은 길(web.plan)로 한다."""
    from app.services.apply import web
    out = []
    for f in fields:
        if f.kind in ("photo", "sign"):
            continue
        label = re.sub(r"\s*\d+$", "", f.label) if f.row_no else f.label
        last = (f.section or "").split(" > ")[-1]
        if last and label.startswith(last + " "):   # 격자 표 「고등학교 학교명」 → 칸 이름은 「학교명」, 줄 이름은 제목에
            label = label[len(last) + 1:]
        out.append(web.WebField(sjh=f.id, label=label, type="text", tag="textarea" if f.kind == "essay" else "input",
                                section=f.section or f.header, maxlength=f.limit, required=f.required,
                                kind="essay" if f.kind == "essay" else "text"))
    web._rows(out)
    return out


def _period_key(f, nth: int) -> str | None:
    """「근무기간」「기간」처럼 시작·끝을 한 칸에 적는 칸 → r.묶음.n.시작일~종료일."""
    from app.services.profile import resume
    from app.services.profile.resume_catalog import END_COLS, START_COLS
    if not _PERIOD.search(f.label):
        return None
    sec = resume._section_from_heading(f.section)
    if not sec:
        return None
    cs = resume.cols(sec)
    starts, ends = [c for c in cs if c in START_COLS], [c for c in cs if c in END_COLS]
    return f"r.{sec}.{nth}.{starts[0]}~{ends[0]}" if starts and ends else None


def plan_keys(conn: sqlite3.Connection, pid: int, fields: list[FormField], provider=None) -> dict[str, str]:
    """칸 id → 항목 키. 웹 지원서와 같은 짝 맞추기(규칙 → 자소서 문항 → 제목+이름표 → 남은 칸만 AI 1번)."""
    from app.services.apply import web
    wf = _web_fields(fields)
    rows = web.plan(conn, pid, wf, provider, use_ai=True)
    keys = {r["f"]["sjh"]: r["key"] for r in rows if r["key"]}
    seen: dict[tuple[str, str], int] = {}
    for f in wf:   # 「기간」 한 칸은 웹처럼 시작·끝 두 칸으로 나누지 않고 이어 적는다
        k = (f.section, web.norm_label(f.label))
        seen[k] = seen.get(k, 0) + 1
        if pk := _period_key(f, seen[k]):
            keys[f.sjh] = pk
    return keys


def anchor(field_id: str) -> str:
    return "f-" + re.sub(r"[^A-Za-z0-9]+", "-", field_id)


def _form(conn, fid: int):
    f = conn.execute("SELECT * FROM forms WHERE id = ?", (fid,)).fetchone()
    if f is None:
        raise KeyError(fid)
    return f


def _group(key: str | None, conn, cache: dict) -> str:
    if not key:
        return "기타"
    if key.startswith("essay."):
        qid = int(key.split(".")[1])
        if qid not in cache:
            r = conn.execute("SELECT no FROM essay_questions WHERE id = ?", (qid,)).fetchone()
            cache[qid] = f"자소서 {r[0]}번" if r else "자소서"
        return cache[qid]
    if key.startswith(("cert.", "lang.")):
        return "자격·어학"
    if key == "military":
        return "병역사항"
    if key in BASIC:
        return "기본 정보·학력"
    return "기타"


def _section_group(section: str) -> str:
    """양식의 표 제목(「2. 학력사항」)이 있으면 그 이름으로 묶는다(번호는 뺀다). 자소서 칸은 문항별로."""
    head = (section or "").split(" > ")[0]
    head = re.sub(r"^\s*[\dⅠ-Ⅻ①-⑳]+[.)]?\s*|^\s*[가-하][.)]\s*", "", head).strip()
    return "" if not head or "자기소개" in head or "자소서" in head else head


def view(conn: sqlite3.Connection, fid: int) -> dict:
    f = _form(conn, fid)
    p = conn.execute("SELECT id, company, title FROM postings WHERE id = ?", (f["posting_id"],)).fetchone()
    fields = [FormField(**x) for x in json.loads(f["fields_json"])]
    m, manual = json.loads(f["mapping_json"]), json.loads(f["manual_json"])
    labels = dict(mapping.catalog(conn, f["posting_id"]))
    prof = mapping._profile(conn)
    from app.services.apply import web
    from app.services.profile import resume
    resume.refresh_auto(conn)
    res_items = resume.items(conn)
    res_items.asked = resume.asked_of(m.values())
    from app.services.postings import rules
    marks = rules.marks_of(conn, f["posting_id"])
    rows, cache = [], {}
    img_ok = doc.images_supported(f["format"])
    for fd in fields:
        if fd.kind in ("photo", "sign"):
            name = "증명사진" if fd.kind == "photo" else "서명 이미지"
            img = image_path(conn, fd.kind)
            if not img_ok:
                state, note = "stop", f"HWPX 양식에는 아직 {attach(name, '을')} 못 넣어요. 작성본을 연 뒤 직접 붙여 주세요"
            elif img:
                state, note = "filled", ""
            else:
                state, note = "stop", f"설정에서 {attach(name, '을')} 한 번 올려 두면 들어가요"
            rows.append({**fd.to_dict(), "key": fd.kind, "key_label": name, "value": None, "image": bool(img and img_ok),
                         "source": "image", "state": state, "note": note, "anchor": anchor(fd.id), "group": "사진·서명"})
            continue
        key = m.get(fd.id)
        val = manual.get(fd.id)
        source = "manual" if val else None
        if not val and key:
            val = web.key_value(conn, key, res_items, prof)
            if val and fd.kind != "essay":
                val = rules.scrub(val, marks)   # 자소서 규칙의 「가운뎃점(·) 쓰지 않기」 같은 기호는 이력서 값에서도 뺀다
            source = "data" if val else None
        gone = "" if val else web._not_in_history(res_items, key)
        n = len(val) if val else 0
        if val and fd.limit and n > fd.limit:
            state, note = "over", f"{n:,} / {fd.limit:,}자, {n - fd.limit:,}자 넘었어요"
        elif val:
            state, note = "filled", f"{n:,} / {fd.limit:,}자" if fd.limit else ""
        elif gone:
            state, note = "none", gone + ". 비워 둘게요"
        elif fd.kind == "essay" and key:
            state, note = "wait", "아직 확정한 답이 없어서 비워 둘게요"
        else:
            state, note = "stop", "내 자료에 없는 칸이라 멈췄어요"
        rows.append({**fd.to_dict(), "key": key, "key_label": labels.get(key) or (resume.key_label(key) if (key or "").startswith("r.") else ""), "value": val, "source": source,
                     "state": state, "note": note, "anchor": anchor(fd.id), "group": _section_group(fd.section) or (_group(key, conn, cache) if fd.kind != "essay" or key else "자소서")})
    order = {g: i for i, g in enumerate(GROUPS)}
    groups: dict[str, dict] = {}
    for r in rows:
        g = groups.setdefault(r["group"], {"name": r["group"], "rows": []})
        g["rows"].append(r)
    for g in groups.values():
        states = {r["state"] for r in g["rows"]}
        g["state"] = "stop" if "stop" in states else "over" if "over" in states else "wait" if "wait" in states else "done"
        filled = [r for r in g["rows"] if r["state"] in ("filled", "over")]
        g["summary"] = ", ".join(r["value"].splitlines()[0][:16] for r in filled[:2] if r["kind"] == "text" and r["value"])
        if g["name"].startswith("자소서") and filled:
            g["summary"] = f"{len(filled[0]['value']):,}자" + (f" / {filled[0]['limit']:,}자" if filled[0]["limit"] else "")
    first = {g: i for i, g in enumerate(groups)}   # 양식 제목으로 묶은 건 양식 순서대로
    glist = sorted(groups.values(), key=lambda g: (order.get(g["name"], 50 if g["name"].startswith("자소서") else 10 + first[g["name"]] / 1000), g["name"]))
    run = conn.execute("SELECT * FROM fill_runs WHERE form_id = ? ORDER BY id DESC LIMIT 1", (fid,)).fetchone()
    run = dict(run) if run else None
    if run:
        run["check"] = json.loads(run["check_json"] or "{}")
        run["file_name"] = Path(run["output_path"]).name if run["output_path"] else ""
    done = sum(1 for r in rows if r["state"] in ("filled", "over"))
    for g in glist:
        if g["name"] == "사진·서명":
            g["summary"] = ", ".join(r["key_label"] for r in g["rows"] if r["state"] == "filled")
    return {"form": dict(f), "posting": dict(p), "rows": rows, "groups": glist, "done": done, "total": len(rows),
            "stopped": [r for r in rows if r["state"] == "stop"], "catalog": mapping.catalog(conn, f["posting_id"]),
            "catalog_keys": {k for k, _ in mapping.catalog(conn, f["posting_id"])},
            "run": run}


def set_field(conn: sqlite3.Connection, fid: int, field_id: str, key: str | None = None, manual: str | None = None) -> None:
    f = _form(conn, fid)
    m, man = json.loads(f["mapping_json"]), json.loads(f["manual_json"])
    if key is not None:
        if key:
            m[field_id] = key
        else:
            m.pop(field_id, None)
    if manual is not None:
        if manual.strip():
            man[field_id] = manual.strip()
        else:
            man.pop(field_id, None)
    conn.execute("UPDATE forms SET mapping_json = ?, manual_json = ? WHERE id = ?",
                 (json.dumps(m), json.dumps(man, ensure_ascii=False), fid))
    conn.commit()


def fill(conn: sqlite3.Connection, outputs_dir: Path, fid: int) -> dict:
    """작성본을 새 파일로 쓰고 검사한다. 제출은 하지 않는다."""
    v = view(conn, fid)
    f, p = v["form"], v["posting"]
    values = {r["id"]: r["value"] for r in v["rows"] if r["value"]}
    images = {r["id"]: (image_path(conn, r["kind"]), r["kind"]) for r in v["rows"] if r.get("image")}
    stamp = datetime.now().strftime("%m%d-%H%M%S")
    out = outputs_dir / "지원서" / f"{_safe(p['company'] or '공고')}_{_safe(Path(f['name'] or 'form').stem)}_작성본_{stamp}.{f['format']}"
    rid = conn.execute("INSERT INTO fill_runs(form_id, status, step, total, started_at) VALUES (?, 'running', 0, ?, ?)",
                       (fid, len(v["rows"]), _now())).lastrowid
    conn.commit()
    try:
        n = doc.write_copy(Path(f["file_path"]), values, out, images)
    except (FormError, OSError) as e:
        conn.execute("UPDATE fill_runs SET status = 'stopped', paused_reason = ?, finished_at = ? WHERE id = ?",
                     (str(e), _now(), rid))
        conn.commit()
        raise FormError(str(e) if isinstance(e, FormError) else "작성본을 쓰지 못했어요. 파일이 열려 있으면 닫고 다시 해 주세요.")
    written = doc.cell_texts(out)
    cut = [r["label"] for r in v["rows"] if r["value"] and r["kind"] in ("text", "essay") and written.get(r["id"], "").replace("\r", "") != r["value"].replace("\r", "")]
    check = {
        "over": [{"label": r["label"], "note": r["note"]} for r in v["rows"] if r["state"] == "over"],
        "required_empty": [r["label"] for r in v["rows"] if r["required"] and not r["value"] and not r.get("image")],
        "empty": [r["label"] for r in v["rows"] if not r["value"] and not r.get("image") and r["state"] != "none"],
        "cut": cut,
    }
    status = "done" if not check["empty"] else "paused"
    reason = f"칸 {len(check['empty'])}개를 비워 뒀어요" if check["empty"] else None
    conn.execute("UPDATE fill_runs SET status = ?, step = ?, output_path = ?, check_json = ?, paused_reason = ?, finished_at = ?"
                 " WHERE id = ?", (status, n, str(out), json.dumps(check, ensure_ascii=False), reason, _now(), rid))
    conn.commit()
    return {"id": rid, "written": n, "path": out, "check": check, "status": status}


def forms_for(conn: sqlite3.Connection, pid: int) -> list[dict]:
    return [dict(r) for r in conn.execute("SELECT id, name, format, created_at FROM forms WHERE posting_id = ? ORDER BY id DESC", (pid,))]
