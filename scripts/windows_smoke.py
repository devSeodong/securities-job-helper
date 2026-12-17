"""Windows 배포 exe를 가상 데이터로 실행해 신규 설치·업그레이드·포트 충돌을 검사한다.

실제 사용자 DB/CLI 로그인은 열지 않는다. 출력에는 점검 이름과 성공 여부만 남긴다.
실행: python scripts/windows_smoke.py dist/커리어원장/커리어원장.exe
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import socket
import sqlite3
import subprocess
import tempfile
import time
from urllib.request import Request, urlopen


def get(port, path, headers=None):
    req = Request(f"http://127.0.0.1:{port}{path}", headers=headers or {})
    with urlopen(req, timeout=3) as response:
        return response.read().decode("utf-8")


def old_database(directory, migrations):
    conn = sqlite3.connect(directory / "app.db")
    for path in sorted(migrations.glob("*.sql")):
        if int(path.name[:3]) > 37:
            break
        conn.executescript(path.read_text(encoding="utf-8"))
    conn.execute("PRAGMA user_version=37")
    conn.execute("INSERT INTO resume_items(section,data_json,source) VALUES ('인턴경력',?,'user')",
                 (json.dumps({"회사명": "가상증권", "시작일": "2025-01"}),))
    conn.commit()
    conn.close()


def check(executable: Path, *, upgrade=False, collision=False):
    root = Path(__file__).resolve().parents[1]
    with tempfile.TemporaryDirectory(prefix="sjh-release-") as temp:
        directory = Path(temp)
        if upgrade:
            old_database(directory, root / "app/db/migrations")
        blocker = socket.socket()
        process = None
        try:
            if collision:
                blocker.bind(("127.0.0.1", 47615))
                blocker.listen()
            env = dict(os.environ, SJH_DATA_DIR=temp, SJH_NO_BROWSER="1")
            process = subprocess.Popen([str(executable)], env=env, cwd=temp)
            deadline = time.monotonic() + 90
            port = None
            while time.monotonic() < deadline:
                if process.poll() is not None:
                    raise RuntimeError("실행 파일이 서버 준비 전에 종료됐어요")
                try:
                    port = int((directory / "port.txt").read_text())
                    if json.loads(get(port, "/healthz")).get("app") == "securities-job-helper":
                        break
                except (OSError, ValueError):
                    pass
                time.sleep(0.25)
            else:
                raise RuntimeError("서버가 90초 안에 준비되지 않았어요")
            assert (port != 47615) == collision
            page = get(port, "/home")
            assert "커리어원장" in page
            if collision:
                assert "크롬 확장과 노션 로그인은 연결되지 않아요" in page
            from app.routes.ext import ORIGIN
            hello = json.loads(get(port, "/ext/hello", {"X-SJH": "1", "Origin": ORIGIN}))
            assert hello["ok"]
            assert get(port, "/static/app.css")
            conn = sqlite3.connect(directory / "app.db")
            latest = max(int(p.name[:3]) for p in (root / "app/db/migrations").glob("*.sql"))
            assert conn.execute("PRAGMA user_version").fetchone()[0] == latest
            assert not conn.execute("PRAGMA foreign_key_check").fetchall()
            if upgrade:
                row = conn.execute("SELECT data_json,source FROM resume_items WHERE id=1").fetchone()
                assert json.loads(row[0])["회사명"] == "가상증권" and row[1] == "user"
                assert "미확인" in get(port, "/ledger/evidence/item/1")
            conn.close()
        finally:
            if process is not None:
                process.terminate()
                try:
                    process.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=10)
            blocker.close()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("executable", type=Path)
    args = parser.parse_args()
    if os.name != "nt":
        parser.error("Windows에서 실행해 주세요")
    executable = args.executable.resolve(strict=True)
    for label, options in [("새 설치", {}), ("기존 DB 업그레이드", {"upgrade": True}),
                           ("47615 포트 충돌", {"collision": True})]:
        check(executable, **options)
        print(f"통과: {label}", flush=True)


if __name__ == "__main__":
    main()
