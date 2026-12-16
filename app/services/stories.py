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


# 본문 안 이미지 글자 덩어리. 확장이 이미지 자리에 ⟦IMG:k⟧ 를 남기면 그 자리에 넣는다
IMG_MARK = re.compile(r"⟦IMG:(\d+)⟧")
IMG_OPEN, IMG_CLOSE = "[이미지 글자]", "[/이미지 글자]"
OLD_IMG = "[글 속 이미지 글자]"   # 예전 저장 모양: 본문 맨 뒤 한 덩어리
_INVISIBLE = re.compile(r"[\u200b\u200c\u200d\u2060\ufeff]")


def tidy(text: str) -> str:
    """보이지 않는 글자·줄 끝 공백을 지우고, 빈 줄이 여럿 이어지면 하나로(카페 편집기는 줄마다 빈 문단을 둔다)."""
    text = _INVISIBLE.sub("", (text or "").replace("\u00a0", " ").replace("\r\n", "\n").replace("\r", "\n"))
    text = "\n".join(ln.rstrip() for ln in text.split("\n"))
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def _img_block(paras: list[str]) -> str:
    """이미지 하나의 글자 덩어리. 엉망으로 읽힌 문단(배너 장식 글씨 등)은 뺀다."""
    from app.services.ingest.ocr import garbled
    paras = [p.strip() for p in paras if p and p.strip() and not garbled(p)]
    return f"{IMG_OPEN}\n" + "\n\n".join(paras) + f"\n{IMG_CLOSE}" if paras else ""


def _with_images(text: str, image_texts: list) -> tuple[str, bool]:
    """⟦IMG:k⟧ 자리에 그 이미지 글자를 넣고, 자리를 모르는 이미지 글자는 맨 뒤에. (본문, 이미지 글자가 들어갔는지)"""
    imgs = [[x] if isinstance(x, str) else list(x or []) for x in image_texts or []]
    blocks = [_img_block(ps) for ps in imgs]
    used: set[int] = set()

    def put(m: re.Match) -> str:
        k = int(m.group(1))
        if k >= len(blocks) or k in used or not blocks[k]:
            return ""
        used.add(k)
        return f"\n\n{blocks[k]}\n\n"

    body = IMG_MARK.sub(put, text or "")
    rest = [b for k, b in enumerate(blocks) if b and k not in used]
    body = tidy("\n\n".join([body, *rest]))
    return body, bool(used or rest)


def save(conn: sqlite3.Connection, data_dir: Path, url: str, title: str, text: str,
         image_texts: list | None = None, files: list[tuple[str, bytes]] | None = None, ocr=None) -> tuple[int, str]:
    """(id, 알림 글). 같은 주소면 그 수기에 더한다. image_texts 는 이미지마다 문단 목록(⟦IMG:k⟧ 의 k 번째)."""
    title = re.sub(r"\s*[:|\-]\s*네이버\s*카페\s*$", "", (title or "").strip())[:200]
    row = conn.execute("SELECT * FROM success_stories WHERE url = ?", (url,)).fetchone()
    body, has_img = _with_images(text, image_texts or [])
    if row is None:
        if len(body) < 30 and not files:
            raise ValueError("읽을 글이 거의 없어요. 수기 글이 열린 화면에서 눌러 주세요.")
        sid = conn.execute("INSERT INTO success_stories(url, title, body, ocr_used, updated_at) VALUES (?, ?, ?, ?, ?)",
                           (url, title, body, int(has_img), _now())).lastrowid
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
            body += f"\n\n[첨부: {path.name}]\n{tidy(txt)}"
            added += 1
        else:
            unread += 1
    conn.execute("UPDATE success_stories SET body = ?, files_json = ?, updated_at = ? WHERE id = ?",
                 (body, json.dumps(have, ensure_ascii=False), _now(), sid))
    return added, unread


_SPLIT = re.compile(r"^(\[이미지 글자\]|\[/이미지 글자\]|\[글 속 이미지 글자\]|\[첨부: [^\]\n]*\])$", re.M)


def _parts(body: str) -> list[dict]:
    """본문을 글·이미지 글자·첨부 덩어리로 나눈다(예전 모양 「[글 속 이미지 글자]」는 첨부 전까지가 이미지 글자)."""
    out: list[dict] = []
    kind, title, pos = "text", "", 0
    for m in _SPLIT.finditer(body or ""):
        out.append({"kind": kind, "title": title, "text": body[pos:m.start()]})
        tag, pos = m.group(1), m.end()
        if tag == IMG_CLOSE:
            kind, title = "text", ""
        elif tag in (IMG_OPEN, OLD_IMG):
            kind, title = "image", ""
        else:
            kind, title = "file", tag[len("[첨부: "):-1]
    out.append({"kind": kind, "title": title, "text": (body or "")[pos:]})
    return out


def _paras(text: str) -> list[str]:
    return [p.strip() for p in re.split(r"\n\s*\n", text or "") if p.strip()]


def _key(p: str) -> str:
    return re.sub(r"\s+", "", p)


def _host(url: str) -> str:
    from urllib.parse import urlsplit
    return (urlsplit(url or "").hostname or "").removeprefix("www.").removeprefix("m.")


def banners(conn, sid: int, url: str) -> set[str]:
    """같은 사이트의 다른 수기 이미지 글자에도 똑같이 나온 문단(카페 배너). 띄어쓰기는 무시하고 견준다."""
    host, mine, seen = _host(url), set(), set()
    if not host:
        return set()
    for r in conn.execute("SELECT id, url, body FROM success_stories"):
        if _host(r["url"]) != host:
            continue
        keys = {_key(p) for part in _parts(r["body"]) if part["kind"] == "image" for p in _paras(part["text"])}
        (mine if r["id"] == sid else seen).update(keys)
    return mine & seen


def sections(conn, story: dict) -> list[dict]:
    """화면에 그릴 덩어리. 빈 줄을 정리하고, 이미지 글자에선 엉망으로 읽힌 문단·다른 수기에도 나온 배너 문단을 뺀다."""
    from app.services.ingest.ocr import garbled
    skip = banners(conn, story["id"], story.get("url") or "")
    out = []
    for part in _parts(story.get("body") or ""):
        if part["kind"] == "image":
            text = "\n\n".join(p for p in _paras(part["text"]) if _key(p) not in skip and not garbled(p))
        else:
            text = tidy(part["text"])
        if text or part["kind"] == "file":
            out.append({**part, "text": text})
    return out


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
