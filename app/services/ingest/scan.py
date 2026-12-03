"""F-01 폴더 연결·변경 감지.

취업 폴더를 훑어 source_files 를 맞춘다. 원본 파일은 읽기만 한다.

- 새 파일 → status 'new'
- 내용(sha256)이 바뀐 파일 → status 'new' (다시 읽기 대상)
- 크기·수정 시각이 같으면 해시를 다시 계산하지 않는다
- 다른 파일과 내용이 같으면 dup_of_id 로 표시하고 읽지 않는다
- 폴더에서 사라진 파일은 기록에서 지운다
"""

from __future__ import annotations

import hashlib
import sqlite3
from dataclasses import dataclass, field
from pathlib import Path

KIND_BY_SUFFIX = {
    ".pdf": "pdf",
    ".docx": "docx",
    ".hwpx": "hwpx",
    ".hwp": "hwp",
    ".xlsx": "etc",
    ".pptx": "etc",
    ".txt": "etc",
    ".md": "etc",
    ".png": "image",
    ".jpg": "image",
    ".jpeg": "image",
    ".bmp": "image",
    ".tif": "image",
    ".tiff": "image",
    ".heic": "image",
}
IGNORED_PREFIXES = ("~$", ".~", ".")  # 워드 임시 파일, 숨김 파일
IGNORED_SUFFIXES = (".url", ".lnk")    # 바로 가기(폴더 정리하기가 만든 것 포함): 자료가 아니다


@dataclass
class ScanResult:
    added: list[int] = field(default_factory=list)
    changed: list[int] = field(default_factory=list)
    unchanged: list[int] = field(default_factory=list)
    duplicates: list[int] = field(default_factory=list)
    removed: int = 0
    unsupported: list[str] = field(default_factory=list)  # 읽을 수 없는 형식 (조용히 버리지 않고 알린다)

    @property
    def to_read(self) -> list[int]:
        return [i for i in self.added + self.changed if i not in self.duplicates]


def file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def iter_candidate_files(root: Path, unsupported: list[str] | None = None):
    for p in sorted(root.rglob("*")):
        if not p.is_file() or p.name.startswith(IGNORED_PREFIXES) or p.suffix.lower() in IGNORED_SUFFIXES:
            continue
        if any(part.startswith(".") for part in p.relative_to(root).parts[:-1]):
            continue
        if p.suffix.lower() in KIND_BY_SUFFIX:
            yield p
        elif unsupported is not None:
            unsupported.append(str(p.relative_to(root)))


def scan_folder(conn: sqlite3.Connection, root: Path) -> ScanResult:
    root = Path(root)
    if not root.is_dir():
        raise FileNotFoundError(f"폴더를 찾을 수 없어요: {root}")

    result = ScanResult()
    seen_paths: set[str] = set()
    known = {r["path"]: r for r in conn.execute("SELECT * FROM source_files")}

    for path in iter_candidate_files(root, result.unsupported):
        key = str(path.resolve())
        seen_paths.add(key)
        stat = path.stat()
        row = known.get(key)

        if row and row["size"] == stat.st_size and row["mtime"] == stat.st_mtime:
            result.unchanged.append(row["id"])
            continue

        sha = file_sha256(path)
        kind = KIND_BY_SUFFIX[path.suffix.lower()]
        if row is None:
            cur = conn.execute(
                "INSERT INTO source_files(path, sha256, size, mtime, kind, status) VALUES (?,?,?,?,?, 'new')",
                (key, sha, stat.st_size, stat.st_mtime, kind),
            )
            file_id = cur.lastrowid
            result.added.append(file_id)
        elif row["sha256"] != sha:
            file_id = row["id"]
            # 청크는 여기서 지우지 않는다. read_file 이 동생의 선택을 기억한 뒤 다시 만든다.
            conn.execute(
                "UPDATE source_files SET sha256=?, size=?, mtime=?, status='new', dup_of_id=NULL, read_at=NULL WHERE id=?",
                (sha, stat.st_size, stat.st_mtime, file_id),
            )
            result.changed.append(file_id)
        else:  # 내용은 같고 시각만 바뀜
            conn.execute("UPDATE source_files SET size=?, mtime=? WHERE id=?", (stat.st_size, stat.st_mtime, row["id"]))
            result.unchanged.append(row["id"])
            continue

        original = conn.execute(
            "SELECT id FROM source_files WHERE sha256 = ? AND id != ? AND dup_of_id IS NULL ORDER BY id LIMIT 1",
            (sha, file_id),
        ).fetchone()
        if original:
            conn.execute("UPDATE source_files SET dup_of_id = ?, status = 'read' WHERE id = ?", (original[0], file_id))
            # 바뀐 결과 다른 파일과 같아졌다면 예전 청크는 원본 쪽에 이미 있으므로 정리한다
            conn.execute(
                "DELETE FROM profile_fields WHERE confirmed_value IS NULL AND source_chunk_id IN "
                "(SELECT id FROM chunks WHERE file_id = ?)",
                (file_id,),
            )
            conn.execute("DELETE FROM chunks WHERE file_id = ?", (file_id,))
            result.duplicates.append(file_id)

    gone = [r["id"] for p, r in known.items() if p not in seen_paths and _under(p, root)]
    for file_id in gone:
        conn.execute("UPDATE source_files SET dup_of_id = NULL, status = 'new' WHERE dup_of_id = ?", (file_id,))
        conn.execute("DELETE FROM source_files WHERE id = ?", (file_id,))
    result.removed = len(gone)

    conn.commit()
    return result


def _under(path: str, root: Path) -> bool:
    try:
        Path(path).relative_to(root.resolve())
        return True
    except ValueError:
        return False
