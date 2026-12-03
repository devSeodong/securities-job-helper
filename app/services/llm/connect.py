"""설정(T-08) 「AI 연결」: 공식 CLI 설치 여부·로그인 상태 확인, 설치·로그인 창 열기.

앱은 로그인 정보를 받거나 읽지 않는다. 로그인은 동생이 새 창에서 공식 CLI 로 직접 하고,
CLI 가 브라우저로 공식 로그인 페이지를 연다. 앱은 「로그인 됐는지」만 묻는다.
- Claude: `claude auth status --json` → loggedIn
- Gemini: 공식 CLI 에 상태 명령이 없어, 로그인 파일(~/.gemini/oauth_creds.json)이 있는지만 본다(내용은 읽지 않음).
- ChatGPT: Codex CLI `codex login status`. ChatGPT 계정으로 로그인했을 때만 연결로 본다(API 키 로그인은 요금이 따로 나가서 안 씀).
"""

from __future__ import annotations

import json
import shlex
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

from app.services.josa import attach
from app.services.llm.cli_path import which

INSTALL = {
    "claude": {
        "win32": 'powershell -NoProfile -ExecutionPolicy Bypass -Command "irm https://claude.ai/install.ps1 | iex"',
        "darwin": "curl -fsSL https://claude.ai/install.sh | bash",
    },
    "gemini": {
        "win32": "npm install -g @google/gemini-cli",
        "darwin": "npm install -g @google/gemini-cli",
    },
    "gpt": {
        "win32": "npm install -g @openai/codex",
        "darwin": "npm install -g @openai/codex",
    },
}
LOGIN = {"claude": "claude auth login --claudeai", "gemini": "gemini", "gpt": "codex login"}
EXE = {"claude": "claude", "gemini": "gemini", "gpt": "codex"}
LABEL = {"claude": "Claude", "gemini": "Gemini", "gpt": "ChatGPT"}


@dataclass
class AiStatus:
    name: str
    label: str
    installed: bool
    logged_in: bool
    note: str = ""


def status(name: str) -> AiStatus:
    label = LABEL[name]
    exe = which(EXE[name])
    if not exe:
        need_node = name in ("gemini", "gpt") and not which("npm")
        return AiStatus(name, label, False, False,
                        "Node.js를 먼저 설치해야 해요 (nodejs.org)." if need_node else "아직 설치되지 않았어요.")
    if name == "claude":
        try:
            out = subprocess.run([exe, "auth", "status", "--json"], capture_output=True, text=True,
                                 encoding="utf-8", timeout=20)
            data = json.loads(out.stdout or "{}")
        except (subprocess.TimeoutExpired, OSError, json.JSONDecodeError):
            return AiStatus(name, label, True, False, "로그인 상태를 확인하지 못했어요.")
        if data.get("loggedIn"):
            sub = data.get("subscriptionType") or ""
            return AiStatus(name, label, True, True, f"{sub} 구독으로 로그인돼 있어요." if sub else "로그인돼 있어요.")
        return AiStatus(name, label, True, False, "로그인이 필요해요.")
    if name == "gpt":
        return _codex_status(exe, label)
    creds = Path.home() / ".gemini" / "oauth_creds.json"
    if creds.exists():
        return AiStatus(name, label, True, True, "구글 계정으로 로그인돼 있어요.")
    return AiStatus(name, label, True, False, "로그인이 필요해요.")


_CODEX: dict[str, tuple[float, AiStatus]] = {}


def _codex_status(exe: str, label: str) -> AiStatus:
    """`codex login status` 는 「Logged in using ChatGPT」·「Logged in using an API key - …」·「Not logged in」을 찍는다.
    API 키 뒷부분은 화면에 옮기지 않는다. 모의 심사가 자리마다 묻지 않게 1분 동안 기억한다."""
    import time
    hit = _CODEX.get(exe)
    if hit and time.monotonic() - hit[0] < 60:
        return hit[1]
    try:
        out = subprocess.run([exe, "login", "status"], capture_output=True, text=True, encoding="utf-8",
                             errors="replace", timeout=20)
        said = (out.stdout or "") + (out.stderr or "")
    except (subprocess.TimeoutExpired, OSError):
        return AiStatus("gpt", label, True, False, "로그인 상태를 확인하지 못했어요.")
    if out.returncode == 0 and "chatgpt" in said.lower():
        st = AiStatus("gpt", label, True, True, "ChatGPT 계정으로 로그인돼 있어요.")
    elif out.returncode == 0 and "api key" in said.lower():
        st = AiStatus("gpt", label, True, False, "API 키로 로그인돼 있어서 쓰지 않아요. 「다시 로그인」으로 ChatGPT 계정에 로그인해 주세요.")
    else:
        st = AiStatus("gpt", label, True, False, "로그인이 필요해요.")
    _CODEX[exe] = (time.monotonic(), st)
    return st


def forget() -> None:
    _CODEX.clear()
    _STATUS.clear()


_STATUS: dict[str, tuple[float, AiStatus]] = {}
STATUS_TTL = 60


def all_status() -> list[AiStatus]:
    """세 CLI 의 로그인 상태. CLI 하나 묻는 데 1~3초씩 걸려서(설정 화면이 늦게 뜨던 것) 한꺼번에 묻고 1분 기억한다.
    로그인·설치 버튼을 누르면 `forget()` 으로 지워 바로 다시 묻는다."""
    import time
    from concurrent.futures import ThreadPoolExecutor
    names = ("claude", "gemini", "gpt")
    now = time.monotonic()
    todo = [n for n in names if not (n in _STATUS and now - _STATUS[n][0] < STATUS_TTL)]
    if todo:
        with ThreadPoolExecutor(len(todo)) as ex:
            for n, st in zip(todo, ex.map(status, todo)):
                _STATUS[n] = (time.monotonic(), st)
    return [_STATUS[n][1] for n in names]


def open_terminal(command: str, title: str) -> None:
    """새 터미널 창에서 명령을 실행한다. 동생이 창에서 직접 진행하고 닫는다."""
    if sys.platform == "win32":
        subprocess.Popen(f'start "{title}" cmd /k {command}', shell=True)
    elif sys.platform == "darwin":
        script = f'tell application "Terminal" to do script {json.dumps(command)}'
        subprocess.Popen(["osascript", "-e", script, "-e", 'tell application "Terminal" to activate'])
    else:
        raise RuntimeError("이 기능은 Windows와 macOS에서만 돼요.")


def open_install(name: str) -> None:
    cmd = INSTALL[name].get(sys.platform)
    if not cmd:
        raise RuntimeError("이 기능은 Windows와 macOS에서만 돼요.")
    if name in ("gemini", "gpt") and not which("npm"):
        raise RuntimeError(f"{LABEL[name]} 프로그램은 Node.js가 있어야 설치돼요. nodejs.org에서 LTS 버전을 먼저 설치해 주세요.")
    open_terminal(cmd, f"{LABEL[name]} 설치")


def open_login(name: str) -> None:
    forget()
    exe = which(EXE[name])
    if not exe:
        raise RuntimeError(f"{attach(LABEL[name], '가')} 아직 설치되지 않았어요. 먼저 「설치하기」를 눌러 주세요.")
    parts = LOGIN[name].split(" ")
    command = " ".join([shlex.quote(exe) if sys.platform != "win32" else f'"{exe}"', *parts[1:]])
    open_terminal(command, f"{LABEL[name]} 로그인")
