"""F-32 폴더 정리하기: 장부가 내린 판정으로 취업 폴더 파일마다 갈 곳을 정하고, 동생이 확인하면 옮긴다.

- AI 호출 없음. 파일 문단이 간 곳(경험 카드·이력서 줄·이력 아님)을 세어 정한다.
  경험 → 「경험/<분류>/<경험 제목>/」(문단이 가장 많이 간 경험, 다른 경험 폴더엔 바로 가기),
  이력서 줄만 → 「이력과 서류/<대분류>/」, 자소서(이름·폴더) → 「자소서/」, 이력 아님만 → 「보관함/」,
  글이 없거나 못 읽은 파일 → 「미분류/」. 장부가 아직 안 읽은 파일은 그대로 둔다.
- md 옆 「이름_첨부/」 폴더는 그 md 와 한 묶음으로 같이 옮긴다(메모·노션 첨부 링크가 안 깨지게).
- 「노션/」은 노션에서 다시 가져오는 곳이라 건드리지 않는다.
- 옮기기만 하고 지우지 않는다. 옮기기 전과 뒤의 파일 목록(개수·크기)이 하나라도 다르면 옮긴 것을 모두 되돌린다.
- 옮긴 기록을 데이터 폴더 tidy/ 에 남겨 「되돌리기」로 원래 자리로 보낸다. DB 의 파일 경로도 같이 고쳐 다시 읽지 않는다.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import sqlite3
import threading
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path, PurePosixPath

from app.db.settings import get_setting, set_setting
from app.services.ingest.scan import IGNORED_PREFIXES, IGNORED_SUFFIXES, KIND_BY_SUFFIX

EXP_DIR = "경험"
DOC_DIR = "이력과 서류"
ESSAY_DIR = "자소서"
KEEP_DIR = "보관함"
ETC_DIR = "미분류"
STAY = ""                                   # 그대로 둠
FIXED_DIRS = ("노션",)                       # 앱이 다시 가져오는 곳
ATTACH_SUFFIX = "_첨부"
ESSAY_RE = re.compile(r"자소서|자기\s*소개서|cover\s*letter", re.I)
UNSAFE_RE = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
MAX_SHORTCUTS = 5
LOG_DIR = "tidy"
LAST = "tidy.last"                          # 마지막 정리 기록 파일 이름(되돌리기용)

# 폴더 읽기(감시)와 정리가 동시에 돌지 않게
LOCK = threading.Lock()


class TidyError(Exception):
    pass


@dataclass
class Unit:
    """한 번에 옮기는 묶음: 파일 하나(+ 옆 「이름_첨부/」 폴더)."""
    rel: str                                # 취업 폴더 안 경로(posix)
    attach: str | None = None               # 같이 옮기는 첨부 폴더(posix)
    files: list[str] = field(default_factory=list)   # 묶음 안 모든 파일(posix)
    dest: str = STAY                        # 갈 폴더(posix), 빈 값 = 그대로
    why: str = ""
    links: list[str] = field(default_factory=list)   # 바로 가기를 둘 다른 경험 폴더

    @property
    def folder(self) -> str:
        return _parent(self.rel)

    @property
    def name(self) -> str:
        return PurePosixPath(self.rel).name

    @property
    def moves(self) -> bool:
        return bool(self.dest) and self.dest != self.folder


def _parent(rel: str) -> str:
    p = str(PurePosixPath(rel).parent)
    return "" if p == "." else p


def _join(folder: str, name: str) -> str:
    return f"{folder}/{name}" if folder else name


def safe_dir(name: str, max_len: int = 50) -> str:
    name = UNSAFE_RE.sub(" ", name or "").strip().strip(".")
    return re.sub(r"\s+", " ", name)[:max_len].strip() or "이름 없음"


def clean_dest(dest: str) -> str:
    """화면에서 받은 갈 곳 → 안전한 상대 폴더(posix). 위로 가는 경로·절대 경로는 막는다."""
    parts = [p for p in re.split(r"[\\/]+", (dest or "").strip()) if p and p != "."]
    if any(p == ".." for p in parts) or re.match(r"^[A-Za-z]:", (dest or "").strip()):
        raise TidyError(f"취업 폴더 안의 폴더만 고를 수 있어요: {dest}")
    return "/".join(safe_dir(p) for p in parts)


def _skipped(rel: PurePosixPath) -> bool:
    return (rel.name.startswith(IGNORED_PREFIXES) or rel.suffix.lower() in IGNORED_SUFFIXES
            or any(p.startswith(".") for p in rel.parts[:-1]))


def inventory(root: Path) -> dict[str, int]:
    """취업 폴더 안 모든 파일(숨김·임시·바로 가기 빼고) → 크기. 정리 전후를 이걸로 맞춘다."""
    out: dict[str, int] = {}
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if not d.startswith(".")]
        for n in filenames:
            p = Path(dirpath) / n
            rel = PurePosixPath(p.relative_to(root).as_posix())
            if _skipped(rel):
                continue
            out[str(rel)] = p.stat().st_size
    return out


def units(root: Path) -> list[Unit]:
    files = sorted(inventory(root))
    present = set(files)
    attach_of: dict[str, str] = {}          # 첨부 폴더 → 그 md
    for f in files:
        p = PurePosixPath(f)
        parent = p.parent
        if parent.name.endswith(ATTACH_SUFFIX):
            md = _join(_parent(str(parent)), parent.name[: -len(ATTACH_SUFFIX)] + ".md")
            if md in present:
                attach_of[str(parent)] = md
    out: dict[str, Unit] = {}
    for f in files:
        parent = str(PurePosixPath(f).parent)
        md = attach_of.get(parent)
        if md:
            u = out.setdefault(md, Unit(md))
            u.attach = parent
            u.files.append(f)
            continue
        u = out.setdefault(f, Unit(f))
        u.files.insert(0, f)
    return sorted(out.values(), key=lambda u: u.rel)


def _paragraph_votes(conn: sqlite3.Connection, root: Path) -> dict[str, dict]:
    """파일(posix 상대 경로)마다 문단이 간 곳 수. 같은 내용 파일은 원본 쪽 판정을 쓴다."""
    rows = {r["id"]: dict(r) for r in conn.execute("SELECT id, path, dup_of_id, skip, status FROM source_files")}
    votes: dict[int, dict] = {}
    q = """SELECT c.file_id, c.excluded, v.verdict, v.experience_id, v.item_id,
                  i.section, i.exp_id AS item_exp, i.source AS item_source, e.status AS exp_status
             FROM chunks c
             LEFT JOIN para_verdicts v ON v.text_hash = c.text_hash
             LEFT JOIN resume_items i ON i.id = v.item_id
             LEFT JOIN experiences e ON e.id = COALESCE(v.experience_id, i.exp_id)
            WHERE TRIM(c.text_clean) != ''"""
    for r in conn.execute(q):
        d = votes.setdefault(r["file_id"], {"exp": Counter(), "item": Counter(), "none": 0, "pending": 0})
        exp = r["experience_id"] or r["item_exp"]
        if r["excluded"]:
            d["none"] += 1
        elif r["verdict"] is None or r["verdict"] == "unclassified":
            d["pending"] += 1
        elif exp and r["exp_status"] != "removed":
            d["exp"][exp] += 1
        elif r["item_id"] and r["section"] and r["item_source"] != "hidden":
            d["item"][r["section"]] += 1
        else:
            d["none"] += 1
    out: dict[str, dict] = {}
    root_r = root.resolve()
    for fid, r in rows.items():
        try:
            rel = Path(r["path"]).relative_to(root_r).as_posix()
        except ValueError:
            continue
        v = votes.get(r["dup_of_id"] or fid) or {"exp": Counter(), "item": Counter(), "none": 0, "pending": 0}
        out[rel] = dict(v, skip=r["skip"], status=r["status"])
    return out


def _exp_dirs(conn: sqlite3.Connection) -> dict[int, tuple[str, str]]:
    """경험 id → (폴더, 제목). 같은 이름 폴더가 겹치면 뒤에 번호를 붙인다."""
    out: dict[int, tuple[str, str]] = {}
    used: Counter = Counter()
    for r in conn.execute("SELECT id, title, category FROM experiences WHERE status != 'removed' ORDER BY id"):
        base = f"{EXP_DIR}/{safe_dir(r['category'] or '기타')}/{safe_dir(r['title'] or '경험')}"
        used[base] += 1
        out[r["id"]] = (base if used[base] == 1 else f"{base} ({used[base]})", r["title"] or "경험")
    return out


def _group_of(section: str) -> str:
    from app.services.profile.resume_catalog import SECTIONS
    s = SECTIONS.get(section)
    return s.group if s else section


def plan(conn: sqlite3.Connection, root: Path) -> list[Unit]:
    root = Path(root)
    if not root.is_dir():
        raise TidyError(f"폴더를 찾을 수 없어요: {root}")
    votes = _paragraph_votes(conn, root)
    exp_dirs = _exp_dirs(conn)
    out = units(root)
    for u in out:
        top = u.rel.split("/")[0] if "/" in u.rel else ""
        if top in FIXED_DIRS:
            u.dest, u.why = STAY, "노션에서 다시 가져오는 곳이라 그대로 둬요"
            continue
        total = {"exp": Counter(), "item": Counter(), "none": 0, "pending": 0}
        known = skip = 0
        for f in u.files:
            v = votes.get(f)
            if not v:
                continue
            known += 1
            skip += 1 if v["skip"] else 0
            total["exp"].update(v["exp"])
            total["item"].update(v["item"])
            total["none"] += v["none"]
            total["pending"] += v["pending"]
        n_exp = sum(total["exp"].values())
        n_item = sum(total["item"].values())
        if ESSAY_RE.search(u.rel):
            u.dest, u.why = ESSAY_DIR, "이름이나 폴더에 자소서가 들어 있어요"
        elif known and skip == known:
            u.dest, u.why = KEEP_DIR, "장부에서 뺀 파일이에요"
        elif n_exp:
            ranked = sorted(total["exp"].items(), key=lambda kv: (-kv[1], kv[0]))
            main, n_main = ranked[0]
            folder, title = exp_dirs.get(main, (f"{EXP_DIR}/기타/경험 {main}", f"경험 {main}"))
            u.dest = folder
            others = [exp_dirs[e][1] for e, _ in ranked[1:] if e in exp_dirs]
            u.links = [exp_dirs[e][0] for e, _ in ranked[1:MAX_SHORTCUTS + 1] if e in exp_dirs and exp_dirs[e][0] != folder]
            u.why = f"「{title}」 문단 {n_main}개"
            if others:
                u.why += f" · 다른 경험 {len(others)}개에도 나와요"
        elif n_item:
            section, n = total["item"].most_common(1)[0]
            group = _group_of(section)
            u.dest, u.why = f"{DOC_DIR}/{safe_dir(group)}", f"이력서 「{section}」 문단 {n}개"
        elif total["pending"]:
            u.dest, u.why = STAY, f"장부가 아직 안 읽은 문단 {total['pending']}개가 있어 그대로 둬요"
        elif total["none"]:
            u.dest, u.why = KEEP_DIR, f"경험·이력 내용이 없어요(문단 {total['none']}개)"
        elif (known and all(votes[f]["status"] == "new" for f in u.files if f in votes)) or (
                not known and any(PurePosixPath(f).suffix.lower() in KIND_BY_SUFFIX for f in u.files)):
            u.dest, u.why = STAY, "아직 안 읽은 파일이라 그대로 둬요"
        else:
            u.dest, u.why = ETC_DIR, "읽을 수 있는 글이 없어요" if known else "앱이 읽지 못하는 형식이에요"
        if u.dest and u.dest == u.folder:
            u.why = "이미 그 자리에 있어요"
    return out


def choices(conn: sqlite3.Connection, units_: list[Unit]) -> list[str]:
    """갈 곳 고르기 목록: 정해 둔 폴더들 + 지금 있는 폴더."""
    from app.services.profile.resume_catalog import GROUPS
    dirs = {u.dest for u in units_ if u.dest} | {d for d, _ in _exp_dirs(conn).values()}
    dirs |= {f"{DOC_DIR}/{safe_dir(g)}" for g, _ in GROUPS} | {ESSAY_DIR, KEEP_DIR, ETC_DIR}
    dirs |= {u.folder for u in units_ if u.folder}
    return sorted(dirs)


# 옮기기 ------------------------------------------------------------------

def _free(root: Path, dest: str, unit: Unit) -> tuple[str, str | None]:
    """갈 폴더 안에서 겹치지 않는 (파일 이름, 첨부 폴더 이름). 첨부가 있으면 md 와 첨부 폴더 이름을 같이 바꾼다."""
    d = root / dest
    stem, suffix = Path(unit.name).stem, Path(unit.name).suffix
    n = 1
    while True:
        s = stem if n == 1 else f"{stem} ({n})"
        name, att = s + suffix, (s + ATTACH_SUFFIX if unit.attach else None)
        if not (d / name).exists() and not (att and (d / att).exists()):
            return name, att
        n += 1


def _write_log(path: Path, log: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(log, ensure_ascii=False, indent=1), encoding="utf-8")


def _remap(before: dict[str, int], moves: list[dict]) -> dict[str, int]:
    out = dict(before)
    for m in moves:
        src, dst = m["from"], m["to"]
        for k in [k for k in out if k == src or k.startswith(src + "/")]:
            out[dst + k[len(src):]] = out.pop(k)
    return out


def _move(root: Path, src: str, dst: str) -> None:
    target = root / dst
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists():
        raise TidyError(f"같은 이름이 이미 있어요: {dst}")
    shutil.move(str(root / src), str(target))


def _prune(root: Path, dirs: set[str]) -> list[str]:
    """옮기고 나서 빈 폴더만 지운다(파일이 하나라도 있으면 그대로)."""
    gone = []
    for d in sorted(dirs, key=lambda x: -x.count("/")):
        p = root / d
        while p != root and p.is_dir() and not any(p.iterdir()):
            p.rmdir()
            gone.append(p.relative_to(root).as_posix())
            p = p.parent
    return gone


def _update_db(conn: sqlite3.Connection, root: Path, moves: list[dict]) -> None:
    root_r = root.resolve()
    rows = conn.execute("SELECT id, path FROM source_files").fetchall()
    for m in moves:
        src = (root_r / m["from"]).as_posix()
        dst = (root_r / m["to"]).as_posix()
        for r in rows:
            p = Path(r["path"]).as_posix()
            if p == src or p.startswith(src + "/"):
                new = Path(dst + p[len(src):])
                conn.execute("UPDATE source_files SET path = ? WHERE id = ?", (str(new), r["id"]))
    # 주소로 넣기가 기억하는 파일 자리도 같이
    saved = get_setting(conn, "links.saved") or {}
    hit = False
    for v in saved.values():
        for m in moves:
            if v.get("path") == m["from"]:
                v["path"], hit = m["to"], True
    if hit:
        set_setting(conn, "links.saved", saved)
    conn.commit()


def _shortcut(root: Path, folder: str, target: str) -> str:
    d = root / folder
    d.mkdir(parents=True, exist_ok=True)
    name = f"{Path(target).stem} (바로 가기).url"
    p = d / name
    n = 2
    while p.exists():
        p = d / f"{Path(target).stem} (바로 가기 {n}).url"
        n += 1
    p.write_text(f"[InternetShortcut]\r\nURL={(root / target).resolve().as_uri()}\r\n", encoding="utf-8")
    return p.relative_to(root).as_posix()


def run(conn: sqlite3.Connection, root: Path, data_dir: Path, dests: dict[str, str]) -> dict:
    """dests: {묶음 rel: 갈 폴더}. 빠진 묶음은 앱이 정한 곳으로. 결과 요약을 돌려준다."""
    root = Path(root)
    if not LOCK.acquire(timeout=120):
        raise TidyError("폴더를 읽는 중이에요. 잠시 뒤 다시 눌러 주세요.")
    try:
        units_ = plan(conn, root)
        for u in units_:
            if u.rel in dests:
                d = clean_dest(dests[u.rel])
                if d != u.dest:
                    u.dest, u.links = d, []
        todo = [u for u in units_ if u.moves]
        before = inventory(root)
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        log_path = Path(data_dir) / LOG_DIR / f"정리기록_{stamp}.json"
        log = {"root": str(root.resolve()), "at": datetime.now().isoformat(timespec="seconds"),
               "files": len(before), "bytes": sum(before.values()), "moves": [], "shortcuts": [], "pruned": []}
        done: list[dict] = []
        try:
            for u in todo:
                name, att = _free(root, u.dest, u)
                pair = [{"from": u.rel, "to": _join(u.dest, name)}]
                if u.attach:
                    pair.append({"from": u.attach, "to": _join(u.dest, att)})
                for m in pair:
                    _move(root, m["from"], m["to"])
                    done.append(m)
                    log["moves"] = done
                    _write_log(log_path, log)
            after = inventory(root)
            if after != _remap(before, done):
                raise TidyError("옮긴 뒤 파일 수나 크기가 달라져서 모두 되돌렸어요.")
        except Exception:
            _undo_moves(root, done)
            log["moves"], log["undone"] = [], datetime.now().isoformat(timespec="seconds")
            _write_log(log_path, log)
            raise
        _update_db(conn, root, done)
        log["pruned"] = _prune(root, {_parent(m["from"]) for m in done if _parent(m["from"])})
        moved_to = {m["from"]: m["to"] for m in done}
        for u in todo:
            for folder in u.links:
                log["shortcuts"].append(_shortcut(root, folder, moved_to[u.rel]))
        _write_log(log_path, log)
        if done:
            set_setting(conn, LAST, log_path.name)
        return {"moved": sum(1 for u in todo), "files": sum(len(u.files) for u in todo),
                "total": len(before), "shortcuts": len(log["shortcuts"]), "log": log_path.name}
    finally:
        LOCK.release()


def _undo_moves(root: Path, moves: list[dict]) -> list[dict]:
    back = []
    for m in reversed(moves):
        if (root / m["to"]).exists() and not (root / m["from"]).exists():
            _move(root, m["to"], m["from"])
            back.append({"from": m["to"], "to": m["from"]})
    return back


def last(conn: sqlite3.Connection, data_dir: Path) -> dict | None:
    name = get_setting(conn, LAST)
    p = Path(data_dir) / LOG_DIR / (name or "")
    if not name or not p.is_file():
        return None
    log = json.loads(p.read_text(encoding="utf-8"))
    return None if log.get("undone") or not log.get("moves") else log


def undo(conn: sqlite3.Connection, root: Path, data_dir: Path) -> dict:
    root = Path(root)
    name = get_setting(conn, LAST)
    log = last(conn, data_dir)
    if not log:
        raise TidyError("되돌릴 정리 기록이 없어요.")
    if Path(log["root"]) != root.resolve():
        raise TidyError("정리할 때와 취업 폴더가 달라서 되돌릴 수 없어요.")
    if not LOCK.acquire(timeout=120):
        raise TidyError("폴더를 읽는 중이에요. 잠시 뒤 다시 눌러 주세요.")
    try:
        for s in log.get("shortcuts", []):
            p = root / s
            if p.is_file() and p.suffix == ".url":
                p.unlink()
        before = inventory(root)
        back = _undo_moves(root, log["moves"])
        missed = len(log["moves"]) - len(back)
        if inventory(root) != _remap(before, back):
            raise TidyError("되돌린 뒤 파일 수가 달라졌어요. 정리 기록을 확인해 주세요.")
        _update_db(conn, root, back)
        _prune(root, {_parent(m["from"]) for m in back if _parent(m["from"])}
               | {_parent(s) for s in log.get("shortcuts", []) if _parent(s)})
        log["undone"] = datetime.now().isoformat(timespec="seconds")
        _write_log(Path(data_dir) / LOG_DIR / name, log)
        return {"back": len(back), "missed": missed}
    finally:
        LOCK.release()
