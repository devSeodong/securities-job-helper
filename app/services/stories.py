"""합격 수기(F-30). 동생이 크롬에서 연 글 한 건을 확장 패널 「이 글을 합격 수기로 저장」으로 넣는다.

- 카페를 앱이 돌아다니며 모으지 않는다(약관). 동생이 연 글 하나, 동생이 누를 때만.
- 글 + 글 속 큰 이미지 글자 인식 + 첨부(PDF·HWP·DOCX·이미지)를 확장이 동생 크롬 로그인 그대로 받아 보내면 앱이 읽어 합친다.
  첨부 원본은 데이터 폴더 stories/<id>/ 에 둔다.
- 남의 경험이라 중심 장부(내 경험·이력서)에는 넣지 않는다. 회사 분석 화면에서 회사별로 본다.
- 같은 주소를 다시 저장하면 새 첨부를 더하고, 글이 늘었을 때만 본문을 바꾼다.
"""

from __future__ import annotations

import json
import re
import sqlite3
import tempfile
from collections import Counter
from datetime import datetime
from pathlib import Path

MAX_FILE = 20 * 1024 * 1024
MAX_FILES = 6
KINDS = {".pdf": "pdf", ".docx": "docx", ".hwpx": "hwpx", ".hwp": "hwp", ".txt": "etc", ".md": "etc",
         ".png": "image", ".jpg": "image", ".jpeg": "image", ".bmp": "image", ".gif": "image", ".webp": "image"}
SIGS = ((b"%PDF", ".pdf"), (b"\x89PNG", ".png"), (b"\xff\xd8\xff", ".jpg"), (b"PK\x03\x04", ".docx"),
        (b"\xd0\xcf\x11\xe0", ".hwp"), (b"GIF8", ".gif"))
UNSAFE = re.compile(r'[\\/:*?"<>|\x00-\x1f]+')


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _suffix(name: str, data: bytes) -> str:
    """이름에 확장자가 없거나 틀려도(카페 첨부 주소) 파일 앞부분으로 가린다."""
    suf = Path(name).suffix.lower()
    for sig, s in SIGS:
        if data.startswith(sig):
            if s == ".docx" and suf in (".hwpx", ".docx"):
                return suf
            if s == ".hwp" and suf in (".hwp", ".doc"):
                return ".hwp"
            return s
    return suf if suf in KINDS else ""


def read_file(name: str, data: bytes, ocr=None) -> str:
    """첨부 하나의 글. 못 읽으면 빈 글."""
    from app.services.ingest.extract import ExtractError, extract
    suf = _suffix(name, data)
    if not suf:
        return ""
    with tempfile.TemporaryDirectory() as d:
        p = Path(d) / f"file{suf}"
        p.write_bytes(data)
        try:
            blocks = extract(p, KINDS[suf], ocr)
        except (ExtractError, Exception):   # 깨진 파일·모르는 형식은 원본만 남긴다
            return ""
    return "\n".join(b.text for b in blocks if b.text and b.text.strip()).strip()


def _safe(name: str) -> str:
    return UNSAFE.sub(" ", name).strip().strip(".")[:80] or "첨부"


def guess_company(conn, title: str, body: str) -> str:
    """제목에 나온 회사 이름(공고·회사 분석에 있는 회사) → 없으면 본문에 가장 많이 나온 회사."""
    from app.services.company import swot
    names = {c["company"] for c in swot.all_companies(conn)}
    names |= {a for a in swot.aliases(conn)}
    names = sorted((n for n in names if len(n) >= 2), key=len, reverse=True)
    for n in names:
        if n in title:
            return n
    cnt = Counter({n: body.count(n) for n in names if body.count(n)})
    return cnt.most_common(1)[0][0] if cnt else ""


def save(conn: sqlite3.Connection, data_dir: Path, url: str, title: str, text: str,
         image_texts: list[str] | None = None, files: list[tuple[str, bytes]] | None = None, ocr=None) -> tuple[int, str]:
    """(id, 알림 글). 같은 주소면 그 수기에 더한다."""
    title = re.sub(r"\s*[:|\-]\s*네이버\s*카페\s*$", "", (title or "").strip())[:200]
    text = (text or "").strip()
    parts = [p for p in (image_texts or []) if p.strip()]
    row = conn.execute("SELECT * FROM success_stories WHERE url = ?", (url,)).fetchone()
    body = text + ("\n\n[글 속 이미지 글자]\n" + "\n\n".join(parts) if parts else "")
    if row is None:
        if len(body) < 30 and not files:
            raise ValueError("읽을 글이 거의 없어요. 수기 글이 열린 화면에서 눌러 주세요.")
        sid = conn.execute("INSERT INTO success_stories(url, title, body, ocr_used, updated_at) VALUES (?, ?, ?, ?, ?)",
                           (url, title, body, int(bool(parts)), _now())).lastrowid
        msg = "합격 수기를 저장했어요."
    else:
        sid = row["id"]
        if len(body) > len(row["body"].split("\n\n[첨부:")[0]) + 50:
            rest = row["body"][len(row["body"].split("\n\n[첨부:")[0]):]
            conn.execute("UPDATE success_stories SET body = ?, updated_at = ? WHERE id = ?", (body + rest, _now(), sid))
            msg = "이미 저장한 수기라 늘어난 글로 바꿨어요."
        else:
            msg = "이미 저장한 수기예요."
    n_new, unread = add_files(conn, data_dir, sid, files or [], ocr)
    if n_new:
        msg += f" 첨부 {n_new}개도 읽어 붙였어요."
    if unread:
        msg += f" 글자를 못 읽은 첨부 {unread}개는 원본만 남겼어요."
    cur = conn.execute("SELECT title, body, company FROM success_stories WHERE id = ?", (sid,)).fetchone()
    if not cur["company"] and (c := guess_company(conn, cur["title"], cur["body"])):
        conn.execute("UPDATE success_stories SET company = ? WHERE id = ?", (c, sid))
        msg += f" 「{c}」 수기로 묶었어요."
    conn.commit()
    return sid, msg


def add_files(conn, data_dir: Path, sid: int, files: list[tuple[str, bytes]], ocr=None) -> tuple[int, int]:
    """첨부를 stories/<id>/ 에 두고 글을 본문 뒤에 붙인다. 같은 이름·같은 크기는 한 번만. (붙인 수, 못 읽은 수)"""
    row = conn.execute("SELECT body, files_json FROM success_stories WHERE id = ?", (sid,)).fetchone()
    have = json.loads(row["files_json"] or "[]")
    folder = data_dir / "stories" / str(sid)
    body, added, unread = row["body"], 0, 0
    for name, data in files[:MAX_FILES]:
        if not data or len(data) > MAX_FILE or data[:15].lstrip().lower().startswith((b"<!doctype", b"<html")):
            continue   # 다운로드 대신 로그인·안내 화면이 온 것
        name = _safe(name)
        if any(f.get("orig", f["name"]) == name and f["size"] == len(data) for f in have):
            continue
        folder.mkdir(parents=True, exist_ok=True)
        suf = _suffix(name, data)
        path = folder / (name if Path(name).suffix.lower() == suf or not suf else name + suf)
        n = 2
        while path.exists():
            path = path.with_name(f"{path.stem} ({n}){path.suffix}")
            n += 1
        path.write_bytes(data)
        txt = read_file(name, data, ocr)
        have.append({"name": path.name, "orig": name, "size": len(data), "chars": len(txt)})
        if txt:
            body += f"\n\n[첨부: {path.name}]\n{txt}"
            added += 1
        else:
            unread += 1
    conn.execute("UPDATE success_stories SET body = ?, files_json = ?, updated_at = ? WHERE id = ?",
                 (body, json.dumps(have, ensure_ascii=False), _now(), sid))
    return added, unread


def all_stories(conn, company: str | None = None) -> list[dict]:
    from app.services.company import swot
    rows = [dict(r) for r in conn.execute(
        "SELECT id, url, title, company, length(body) AS n, files_json, created_at FROM success_stories ORDER BY id DESC")]
    for r in rows:
        r["files"] = json.loads(r.pop("files_json") or "[]")
    if company is not None:
        k = swot.key(conn, company)
        rows = [r for r in rows if r["company"] and swot.key(conn, r["company"]) == k]
    return rows


def get(conn, sid: int) -> dict:
    row = conn.execute("SELECT * FROM success_stories WHERE id = ?", (sid,)).fetchone()
    if row is None:
        raise KeyError(sid)
    d = dict(row)
    d["files"] = json.loads(d.pop("files_json") or "[]")
    return d


def set_company(conn, sid: int, company: str) -> None:
    conn.execute("UPDATE success_stories SET company = ? WHERE id = ?", (company.strip()[:80], sid))
    conn.commit()


def remove(conn, data_dir: Path, sid: int) -> None:
    import shutil
    conn.execute("DELETE FROM success_stories WHERE id = ?", (sid,))
    conn.commit()
    shutil.rmtree(data_dir / "stories" / str(sid), ignore_errors=True)


def last_id(conn) -> int | None:
    r = conn.execute("SELECT id FROM success_stories ORDER BY COALESCE(updated_at, created_at) DESC, id DESC LIMIT 1").fetchone()
    return r[0] if r else None
