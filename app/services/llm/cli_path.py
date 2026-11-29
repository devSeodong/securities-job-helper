"""AI CLI 실행 파일 찾기.

앱을 켠 뒤에 「설치하기」로 CLI 를 설치하면, 설치 프로그램이 PATH 에 넣은 폴더(~/.local/bin 등)가
이미 떠 있는 앱의 PATH 에는 없다. 맥에서 Finder·Dock 으로 연 앱은 셸 설정의 PATH 도 못 받는다.
그래서 공식 설치 프로그램과 npm 이 흔히 쓰는 폴더를 PATH 뒤에 붙인 뒤 찾는다.
PATH 에 붙이면 CLI 가 부르는 node 같은 것도 같이 찾아진다.
"""

from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path


def extra_dirs() -> list[Path]:
    home = Path.home()
    dirs = [home / ".local" / "bin", home / ".claude" / "local", home / ".npm-global" / "bin"]
    if sys.platform == "win32":
        for env in ("APPDATA", "LOCALAPPDATA", "ProgramFiles"):
            base = os.environ.get(env)
            if base:
                dirs += [Path(base) / "npm", Path(base) / "nodejs"]
    else:
        dirs += [Path("/opt/homebrew/bin"), Path("/usr/local/bin"), home / ".volta" / "bin"]
        nvm = home / ".nvm" / "versions" / "node"
        if nvm.is_dir():
            dirs += sorted((p / "bin" for p in nvm.iterdir()), reverse=True)
    return dirs


def extend_path() -> None:
    parts = os.environ.get("PATH", "").split(os.pathsep)
    add = [str(d) for d in extra_dirs() if d.is_dir() and str(d) not in parts]
    if add:
        os.environ["PATH"] = os.pathsep.join(parts + add)


def which(name: str) -> str | None:
    extend_path()
    return shutil.which(name)
