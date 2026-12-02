"""F-26 빠른 메모 · F-27 사진 넣기.

앱에서 넣은 메모와 사진을 취업 폴더에 실제 파일로 저장한다. 그다음은 폴더에 직접 넣은 파일과 똑같이 읽힌다.
기존 파일은 절대 고치거나 덮어쓰지 않는다. 이름이 겹치면 번호를 붙인다.
"""

from __future__ import annotations

import re
from datetime import datetime
from pathlib import Path

MEMO_DIR = "메모"
PHOTO_DIR = "사진"
MAX_IMAGE_BYTES = 20 * 1024 * 1024

# 확장자별 파일 앞부분 서명. 이름만 바꾼 다른 파일을 막는다.
IMAGE_SIGNATURES = {
    ".png": (b"\x89PNG\r\n\x1a\n",),
    ".jpg": (b"\xff\xd8\xff",),
    ".jpeg": (b"\xff\xd8\xff",),
    ".bmp": (b"BM",),
    ".tif": (b"II*\x00", b"MM\x00*"),
    ".tiff": (b"II*\x00", b"MM\x00*"),
    ".heic": (),  # ftyp 상자 위치가 4바이트 뒤라 따로 검사
}
UNSAFE_RE = re.compile(r'[\\/:*?"<>|\x00-\x1f]+')


class InboxError(ValueError):
    pass


def safe_name(name: str, max_len: int = 40) -> str:
    name = UNSAFE_RE.sub(" ", name).strip().strip(".")
    name = re.sub(r"\s+", " ", name)
    return name[:max_len].strip() or "메모"


def unique_path(directory: Path, filename: str) -> Path:
    p = directory / filename
    stem, suffix = p.stem, p.suffix
    n = 2
    while p.exists():
        p = directory / f"{stem} ({n}){suffix}"
        n += 1
    return p


def _today() -> str:
    return datetime.now().strftime("%Y-%m-%d")


# 경험 틀에서 채우지 않은 줄(「- 소속: ［모름］」, 「- 」)은 저장하지 않는다. 장부가 「모름」을 사실로 읽지 않게
_BLANK_LINE = re.compile(r"^\s*(?:[-*]|\d+[.)])\s*(?:[^:：\n]{1,30}[:：])?\s*(?:［모름］|\[모름\])?\s*$")


def _drop_blanks(body: str) -> str:
    return "\n".join(l for l in body.split("\n") if not _BLANK_LINE.match(l)).strip()


def save_memo(folder: Path, title: str, body: str) -> Path:
    """메모를 마크다운(.md) 파일로 남긴다. 본문이 「# 제목」으로 시작하면 그 줄을 제목으로 쓴다."""
    body = _drop_blanks(body.strip().replace("\r\n", "\n"))
    if not body:
        raise InboxError("메모 내용이 비어 있어요.")
    first = body.splitlines()[0]
    heading = re.match(r"#{1,6}\s+(.+)", first)
    title = title.strip() or (heading.group(1) if heading else first)[:30].strip("#* ").strip() or "메모"
    directory = Path(folder) / MEMO_DIR
    directory.mkdir(parents=True, exist_ok=True)
    path = unique_path(directory, f"{_today()}_{safe_name(title)}.md")
    stamp = datetime.now().strftime("%Y-%m-%d %H:%M")
    head = "" if first.startswith("# ") else f"# {title}\n\n"
    # 메모장에서도 바로 열리도록 UTF-8(BOM)과 Windows 줄바꿈으로 쓴다
    text = f"{head}{body}\n\n---\n작성: {stamp} (커리어원장에서 입력)\n"
    with path.open("x", encoding="utf-8-sig", newline="\r\n") as f:
        f.write(text)
    return path


def _looks_like(ext: str, data: bytes) -> bool:
    if ext == ".heic":
        return data[4:8] == b"ftyp"
    return any(data.startswith(sig) for sig in IMAGE_SIGNATURES[ext])


def save_image(folder: Path, filename: str, data: bytes) -> Path:
    ext = Path(filename or "").suffix.lower()
    if ext not in IMAGE_SIGNATURES:
        raise InboxError(f"사진 파일만 넣을 수 있어요: {filename}")
    if not data:
        raise InboxError("빈 파일이에요.")
    if len(data) > MAX_IMAGE_BYTES:
        raise InboxError("사진 한 장은 20MB까지 넣을 수 있어요.")
    if not _looks_like(ext, data):
        raise InboxError(f"사진 파일이 아닌 것 같아요: {filename}")
    stem = Path(filename).stem
    # 붙여넣기로 들어온 이미지는 이름이 image.png 처럼 뻔해서 시각을 붙인다
    if stem.lower() in ("image", "blob", "clipboard", ""):
        stem = "붙여넣기_" + datetime.now().strftime("%H%M%S")
    directory = Path(folder) / PHOTO_DIR
    directory.mkdir(parents=True, exist_ok=True)
    path = unique_path(directory, f"{_today()}_{safe_name(stem)}{'.jpg' if ext == '.jpeg' else ext}")
    with path.open("xb") as f:
        f.write(data)
    return path
