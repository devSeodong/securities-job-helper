"""앱 경로 설정.

데이터 폴더는 실행 파일과 분리한다. exe를 새 버전으로 바꿔도 app.db와 결과 파일은 남는다.
우선순위: 환경 변수 SJH_DATA_DIR > Windows %LOCALAPPDATA%\\SecuritiesJobHelper > ~/.securities-job-helper
"""

from __future__ import annotations

import os
import sys
from dataclasses import dataclass
from pathlib import Path

APP_DIR_NAME = "SecuritiesJobHelper"


def default_data_dir() -> Path:
    env = os.environ.get("SJH_DATA_DIR")
    if env:
        return Path(env)
    local = os.environ.get("LOCALAPPDATA")
    if sys.platform == "win32" and local:
        return Path(local) / APP_DIR_NAME
    return Path.home() / ".securities-job-helper"


def resource_dir() -> Path:
    """템플릿·정적 파일 위치. PyInstaller로 묶이면 _MEIPASS 아래에 풀린다."""
    base = getattr(sys, "_MEIPASS", None)
    if base:
        return Path(base) / "app"
    return Path(__file__).resolve().parent


@dataclass(frozen=True)
class Paths:
    data_dir: Path

    @property
    def db_path(self) -> Path:
        return self.data_dir / "app.db"

    @property
    def outputs_dir(self) -> Path:
        return self.data_dir / "outputs"

    @property
    def backups_dir(self) -> Path:
        return self.data_dir / "backups"

    @property
    def logs_dir(self) -> Path:
        return self.data_dir / "logs"

    def ensure(self) -> "Paths":
        for d in (self.data_dir, self.outputs_dir, self.backups_dir, self.logs_dir):
            d.mkdir(parents=True, exist_ok=True)
        return self
