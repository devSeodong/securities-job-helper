"""F-26 빠른 메모 · F-27 사진·첨부 넣기.

앱에서 넣은 메모와 첨부를 취업 폴더에 실제 파일로 저장한다. 그다음은 폴더에 직접 넣은 파일과 똑같이 읽힌다.
메모에 단 첨부는 그 메모 옆 「날짜_제목_첨부/」 폴더에 두고 메모 맨 아래 「## 첨부」에 링크를 적어 한 묶음이 된다
(장부 정리도 첨부 글을 그 메모의 첨부로 읽는다, `attached_to`). 메모 없이 첨부만 넣으면 「첨부/」 에 둔다.
기존 파일은 절대 고치거나 덮어쓰지 않는다. 이름이 겹치면 번호를 붙인다.
"""

from __future__ import annotations

import re
import shutil
import uuid
from datetime import datetime
from pathlib import Path

MEMO_DIR = "메모"
PHOTO_DIR = "사진"
ATTACH_DIR = "첨부"          # 메모 없이 넣은 첨부
ATTACH_SUFFIX = "_첨부"     # 「메모/날짜_제목_첨부/」: 그 메모의 첨부
MAX_IMAGE_BYTES = 20 * 1024 * 1024
MAX_FILE_BYTES = 20 * 1024 * 1024
MAX_FILES = 10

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
# 사진 말고 넣을 수 있는 첨부(장부가 읽는 형식). 앞부분 서명으로 이름만 바꾼 파일을 막는다
_ZIP = (b"PK\x03\x04",)
DOC_SIGNATURES = {
    ".pdf": (b"%PDF",),
    ".docx": _ZIP, ".hwpx": _ZIP, ".xlsx": _ZIP, ".pptx": _ZIP,
    ".hwp": (b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1",),
    ".txt": (), ".md": (),   # 글 파일은 따로 검사
}
ATTACH_TYPES = "PDF, 한글(HWP·HWPX), 워드, 엑셀, 파워포인트, 글(TXT·MD), 사진(PNG·JPG·HEIC)"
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


def attached_to(path: Path) -> str | None:
    """「…/이름_첨부/파일」이고 옆에 「이름.md」가 있으면(메모·노션 페이지) 그 md 파일 이름. 아니면 None."""
    parent = Path(path).parent
    if not parent.name.endswith(ATTACH_SUFFIX):
        return None
    md = parent.name[: -len(ATTACH_SUFFIX)] + ".md"
    return md if parent.parent.name == MEMO_DIR or (parent.parent / md).is_file() else None


def check_attachment(filename: str, data: bytes) -> str:
    """넣을 수 있는 첨부인지 본다. 깨끗한 파일 이름을 돌려준다."""
    name = Path(filename or "").name
    ext = Path(name).suffix.lower()
    if ext in IMAGE_SIGNATURES:
        if len(data) > MAX_IMAGE_BYTES:
            raise InboxError(f"사진 한 장은 20MB까지 넣을 수 있어요: {name}")
        if data and not _looks_like(ext, data):
            raise InboxError(f"사진 파일이 아닌 것 같아요: {name}")
    elif ext in DOC_SIGNATURES:
        if len(data) > MAX_FILE_BYTES:
            raise InboxError(f"파일 하나는 20MB까지 넣을 수 있어요: {name}")
        sigs = DOC_SIGNATURES[ext]
        if sigs and data and not any(data.startswith(g) for g in sigs):
            raise InboxError(f"{ext[1:].upper()} 파일이 아닌 것 같아요: {name}")
        if not sigs and b"\x00" in data[:4096]:
            raise InboxError(f"글 파일이 아닌 것 같아요: {name}")
    else:
        raise InboxError(f"이 형식은 넣을 수 없어요: {name}. 넣을 수 있는 것: {ATTACH_TYPES}")
    if not data:
        raise InboxError(f"빈 파일이에요: {name}")
    stem = Path(name).stem
    if stem.lower() in ("image", "blob", "clipboard", ""):   # 붙여넣기로 들어온 사진은 이름이 뻔해서 시각을 붙인다
        stem = "붙여넣기_" + datetime.now().strftime("%H%M%S")
    return f"{safe_name(stem, 60)}{'.jpg' if ext == '.jpeg' else ext}"


# ---------------------------------------------------------------- 잠깐 맡아 두기
# 「경험 초안으로 정리」나 저장 실패로 화면을 다시 그려도 고른 첨부를 잃지 않게, 데이터 폴더에 잠깐 맡아 둔다.
# 저장하면 취업 폴더로 옮기고 지운다. 하루 지난 묶음은 다음에 맡길 때 지운다.

def stage(staging: Path, token: str | None, files: list[tuple[str, bytes]]) -> tuple[str, list[str]]:
    """첨부를 맡긴다. (묶음 표, 못 넣은 까닭들)."""
    _sweep(staging)
    token = token if token and re.fullmatch(r"[0-9a-f]{32}", token) else uuid.uuid4().hex
    errors = []
    d = Path(staging) / token
    for name, data in files:
        if not name and not data:
            continue
        try:
            clean = check_attachment(name, data)
        except InboxError as e:
            errors.append(str(e))
            continue
        if len(staged(staging, token)) >= MAX_FILES:
            errors.append(f"첨부는 한 번에 {MAX_FILES}개까지 넣을 수 있어요.")
            break
        d.mkdir(parents=True, exist_ok=True)
        with unique_path(d, clean).open("xb") as f:
            f.write(data)
    return token, errors


def staged(staging: Path, token: str | None) -> list[Path]:
    if not token or not re.fullmatch(r"[0-9a-f]{32}", token):
        return []
    d = Path(staging) / token
    return sorted(p for p in d.iterdir() if p.is_file()) if d.is_dir() else []


def unstage(staging: Path, token: str | None, names: list[str]) -> None:
    """맡긴 첨부 중 동생이 뺀 것을 지운다(이름만 받고, 그 묶음 안 파일만)."""
    for p in staged(staging, token):
        if p.name in names:
            p.unlink()


def _sweep(staging: Path) -> None:
    root = Path(staging)
    if not root.is_dir():
        return
    now = datetime.now().timestamp()
    for d in root.iterdir():
        if d.is_dir() and now - d.stat().st_mtime > 86400:
            shutil.rmtree(d, ignore_errors=True)


def save_memo(folder: Path, title: str, body: str, attachments: list[Path] | None = None) -> Path:
    """메모를 마크다운(.md) 파일로 남긴다. 본문이 「# 제목」으로 시작하면 그 줄을 제목으로 쓴다.
    attachments(맡겨 둔 파일)가 있으면 옆 「…_첨부/」 폴더로 옮기고 맨 아래에 링크를 적는다.
    글·제목 없이 첨부만 있으면 메모 파일 없이 「첨부/」 에 둔다(돌려주는 값은 그 폴더). 둘 다 없으면 InboxError."""
    body = _drop_blanks((body or "").strip().replace("\r\n", "\n"))
    attachments = [Path(a) for a in attachments or []]
    if not body and not attachments:
        raise InboxError("메모 내용이나 첨부 파일을 넣어 주세요.")
    if not body and not (title or "").strip():   # 제목만 적고 첨부를 넣으면 제목 하나짜리 메모로 묶는다
        directory = Path(folder) / ATTACH_DIR
        directory.mkdir(parents=True, exist_ok=True)
        for a in attachments:
            _move(a, unique_path(directory, f"{_today()}_{a.name}"))
        return directory
    if not body and not attachments:
        raise InboxError("메모 내용이나 첨부 파일을 넣어 주세요.")
    first = body.splitlines()[0] if body else ""
    heading = re.match(r"#{1,6}\s+(.+)", first)
    title = title.strip() or (heading.group(1) if heading else first)[:30].strip("#* ").strip() or "메모"
    directory = Path(folder) / MEMO_DIR
    directory.mkdir(parents=True, exist_ok=True)
    path = unique_path(directory, f"{_today()}_{safe_name(title)}.md")
    stamp = datetime.now().strftime("%Y-%m-%d %H:%M")
    head = "" if first.startswith("# ") else f"# {title}\n\n" if body else f"# {title}"
    links = ""
    if attachments:
        adir = unique_path(directory, path.stem + ATTACH_SUFFIX)
        adir.mkdir()
        moved = [_move(a, unique_path(adir, a.name)) for a in attachments]
        links = "\n\n## 첨부\n" + "\n".join(f"- [{m.name}](<{adir.name}/{m.name}>)" for m in moved)
    # 링크는 <…> 로 감싸 한글·띄어쓰기를 그대로 둔다(메모장으로 열어도 읽힘). 메모장에서도 바로 열리도록 UTF-8(BOM)과 Windows 줄바꿈으로 쓴다
    text = f"{head}{body}{links}\n\n---\n작성: {stamp} (커리어원장에서 입력)\n"
    with path.open("x", encoding="utf-8-sig", newline="\r\n") as f:
        f.write(text)
    return path


def _move(src: Path, dst: Path) -> Path:
    shutil.move(str(src), str(dst))
    return dst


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
