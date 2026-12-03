"""취업 폴더 고르기: 앱 화면 안에서 이 PC 의 폴더를 눌러 들어가며 고른다.

윈도우 기본 폴더 선택 창은 뒤에서 도는 앱이 띄우면 브라우저 뒤로 숨어서(초점 뺏기 막기) 쓰지 않는다.
앱은 127.0.0.1 에서만 열리고, 여기서는 폴더 이름과 파일 수만 읽는다(파일 내용은 안 읽음).
"""

from __future__ import annotations

import os
import string
import sys
from dataclasses import dataclass, field
from pathlib import Path

MAX_DIRS = 500          # 한 폴더에 하위 폴더가 너무 많으면 앞에서 자른다
MAX_COUNT = 2000        # 파일 수는 이만큼까지만 센다


@dataclass
class Listing:
    path: str
    parent: str | None
    crumbs: list[tuple[str, str]]           # (이름, 경로)
    dirs: list[dict] = field(default_factory=list)
    files: int = 0
    more_files: bool = False
    cut: bool = False
    error: str | None = None


def _home() -> Path:
    return Path(os.environ.get("USERPROFILE") or Path.home())


def starts() -> list[tuple[str, str]]:
    """바로 가기: 바탕화면·문서·다운로드(원드라이브로 옮겨 둔 것도)·드라이브."""
    home = _home()
    out: list[tuple[str, str]] = []
    seen: set[str] = set()

    def add(label: str, p: Path) -> None:
        try:
            if p.is_dir() and str(p.resolve()) not in seen:
                seen.add(str(p.resolve()))
                out.append((label, str(p)))
        except OSError:
            pass
    one = [Path(os.environ[k]) for k in ("OneDrive", "OneDriveConsumer", "OneDriveCommercial") if os.environ.get(k)]
    for label, names in (("바탕화면", ("Desktop", "바탕 화면")), ("문서", ("Documents", "문서")), ("다운로드", ("Downloads",))):
        for base in [home, *one]:
            for n in names:
                add(label, base / n)
    add("내 폴더", home)
    if sys.platform.startswith("win"):
        for letter in string.ascii_uppercase:
            add(f"{letter}: 드라이브", Path(f"{letter}:\\"))
    else:
        add("컴퓨터 전체", Path("/"))
    return out


def _hidden(entry: os.DirEntry) -> bool:
    if entry.name.startswith((".", "$")) or entry.name in ("System Volume Information", "AppData"):
        return True
    attrs = getattr(entry.stat(follow_symlinks=False), "st_file_attributes", 0)
    return bool(attrs & 0x6)     # 숨김(2)·시스템(4)


def listing(path: str | None) -> Listing:
    p = Path(path) if path else _home() / "Desktop"
    if not p.is_dir():
        p = _home()
    p = p.resolve()
    crumbs = [(q.name or str(q), str(q)) for q in reversed([p, *p.parents])]
    out = Listing(str(p), str(p.parent) if p.parent != p else None, crumbs)
    try:
        entries = sorted(os.scandir(p), key=lambda e: e.name.lower())
    except OSError:
        out.error = "이 폴더는 열 수 없어요."
        return out
    for e in entries:
        try:
            if e.is_dir(follow_symlinks=False):
                if _hidden(e):
                    continue
                if len(out.dirs) >= MAX_DIRS:
                    out.cut = True
                    continue
                out.dirs.append({"name": e.name, "path": e.path})
            elif e.is_file() and not e.name.startswith(("~$", ".")):
                if out.files >= MAX_COUNT:
                    out.more_files = True
                else:
                    out.files += 1
        except OSError:
            continue
    return out
