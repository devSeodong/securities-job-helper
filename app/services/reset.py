"""초기화(설정 「다시 시작하기」): 지우기 전에 늘 백업부터 하고, 취업 폴더의 원본 파일은 건드리지 않는다.

- 장부만 비우기(`ledger`): 경험 카드·이력서 항목·채울 칸 질문·문단 판정·직무별 빈 곳·한눈에 요약을 비운다.
  읽어 둔 자료 문단(chunks)·공고·자소서 글·설정은 남긴다. 장부 AI 답 캐시도 지워서 다음 정리 때 정말 새로 읽는다.
  자소서의 문항별 경험 나누기는 옛 경험 번호를 가리켜서 같이 지운다(자소서 글은 그대로).
- 앱 전체 초기화(`all`): 데이터 폴더의 DB 를 처음 켠 상태로 비우고 올린 양식·사진·합격 수기 첨부도 지운다.
  남기는 것: 이번 달 AI 호출 수(한도 계산), 밝기 설정, 결과 폴더(outputs)·백업. AI 로그인은 각 CLI 에 있어 그대로다.

같은 일이 겹치지 않게 장부 정리·폴더 정리가 도는 중이면 하지 않는다.
"""

from __future__ import annotations

import shutil
import sqlite3
from pathlib import Path

from app.services import backup, jobs

LEDGER_TABLES = (
    "experience_conflicts", "experience_digests", "experience_evidence", "experience_sources",
    "item_sources", "para_verdicts", "job_gaps", "essay_plans", "resume_items", "experiences",
)
LEDGER_PURPOSES = ("ledger", "ledger_story", "ledger_audit", "ledger_recheck", "ledger_describe", "exp_digest", "job_gaps")
LEDGER_SETTINGS = ("ledger.%", "resume.stars", "resume.not_same", "gaps.%")
KEEP_TABLES = ("llm_calls", "settings")             # 전체 초기화에서도 남기는(따로 다루는) 표
KEEP_SETTINGS = ("ui.theme",)
DATA_FOLDERS = ("forms", "profile", "stories", "memo_staging")   # 전체 초기화 때 지우는 데이터 폴더 안 폴더


class ResetError(Exception):
    pass


def _busy() -> str | None:
    from app.services.ingest import tidy
    from app.services.ledger import update
    if update.RUN_LOCK.locked() or update.PROGRESS.get("running"):
        return "장부 정리가 도는 중이라 지금은 초기화할 수 없어요. 끝난 뒤 다시 눌러 주세요."
    if tidy.LOCK.locked():
        return "폴더 정리가 도는 중이라 지금은 초기화할 수 없어요. 끝난 뒤 다시 눌러 주세요."
    if any(not j["done"] for j in jobs.JOBS.values()):
        return "AI 작업이 도는 중이라 지금은 초기화할 수 없어요. 끝난 뒤 다시 눌러 주세요."
    return None


def _tables(conn: sqlite3.Connection) -> list[str]:
    return [r[0] for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%' "
        "AND name NOT LIKE 'experiences_fts%' ORDER BY name")]


def _clear_fts(conn: sqlite3.Connection) -> None:
    conn.execute("INSERT INTO experiences_fts(experiences_fts) VALUES ('delete-all')")   # 내용 없는 FTS 는 이렇게 비운다


def _wipe(conn: sqlite3.Connection, fn) -> None:
    conn.commit()
    conn.execute("PRAGMA foreign_keys=OFF")
    try:
        with conn:
            fn()
    finally:
        conn.execute("PRAGMA foreign_keys=ON")


def ledger(conn: sqlite3.Connection, data_dir: Path, backups_dir: Path) -> Path:
    """장부만 비운다. 돌려주는 값은 먼저 만든 백업 파일."""
    if why := _busy():
        raise ResetError(why)
    out = backup.make(conn, data_dir, backups_dir)

    def go() -> None:
        marks = ",".join("?" * len(LEDGER_PURPOSES))
        conn.execute(f"DELETE FROM llm_cache WHERE cache_key IN (SELECT cache_key FROM llm_calls WHERE purpose IN ({marks}))",
                     LEDGER_PURPOSES)
        for t in LEDGER_TABLES:
            conn.execute(f"DELETE FROM {t}")
        conn.execute("DELETE FROM questions WHERE origin != 'essay'")
        _clear_fts(conn)
        for pat in LEDGER_SETTINGS:
            conn.execute("DELETE FROM settings WHERE key LIKE ? AND key != 'ledger.auto'", (pat,))   # 자동 반영 고른 값은 남김
    _wipe(conn, go)
    from app.services.ledger import update
    update.PROGRESS.update(running=False, done=0, total=0)
    return out


def everything(conn: sqlite3.Connection, data_dir: Path, backups_dir: Path) -> Path:
    """앱 전체를 처음 켠 상태로. 돌려주는 값은 먼저 만든 백업 파일."""
    if why := _busy():
        raise ResetError(why)
    out = backup.make(conn, data_dir, backups_dir)

    def go() -> None:
        for t in _tables(conn):
            if t not in KEEP_TABLES:
                conn.execute(f"DELETE FROM {t}")
        _clear_fts(conn)
        marks = ",".join("?" * len(KEEP_SETTINGS))
        conn.execute(f"DELETE FROM settings WHERE key NOT IN ({marks})", KEEP_SETTINGS)
    _wipe(conn, go)
    for name in DATA_FOLDERS:
        shutil.rmtree(data_dir / name, ignore_errors=True)
    return out
