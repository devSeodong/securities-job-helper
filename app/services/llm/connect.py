"""설정(T-08) 「AI 연결」: 공식 CLI 설치 여부·로그인 상태 확인, 설치·로그인 창 열기.

앱은 로그인 정보를 받거나 읽지 않는다. 로그인은 동생이 새 창에서 공식 CLI 로 직접 하고,
CLI 가 브라우저로 공식 로그인 페이지를 연다. 앱은 「로그인 됐는지」만 묻는다.
- Claude: `claude auth status --json` → loggedIn
- Gemini: 공식 CLI 에 상태 명령이 없어, 로그인 파일(~/.gemini/oauth_creds.json)이 있는지만 본다(내용은 읽지 않음).
"""

from __future__ import annotations

import json
import shlex
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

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
}
LOGIN = {"claude": "claude auth login --claudeai", "gemini": "gemini"}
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
    if name == "gpt":
        return AiStatus(name, label, False, False, "구독하면 연결할 수 있게 자리만 있어요.")
    exe = which(name)
    if not exe:
        need_node = name == "gemini" and not which("npm")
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
    creds = Path.home() / ".gemini" / "oauth_creds.json"
    if creds.exists():
        return AiStatus(name, label, True, True, "구글 계정으로 로그인돼 있어요.")
    return AiStatus(name, label, True, False, "로그인이 필요해요.")


def all_status() -> list[AiStatus]:
    return [status(n) for n in ("claude", "gemini", "gpt")]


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
    if name == "gemini" and not which("npm"):
        raise RuntimeError("Gemini CLI는 Node.js가 있어야 설치돼요. nodejs.org에서 LTS 버전을 먼저 설치해 주세요.")
    open_terminal(cmd, f"{LABEL[name]} 설치")


def open_login(name: str) -> None:
    exe = which(name)
    if not exe:
        raise RuntimeError(f"{LABEL[name]}가 아직 설치되지 않았어요. 먼저 「설치하기」를 눌러 주세요.")
    parts = LOGIN[name].split(" ")
    command = " ".join([shlex.quote(exe) if sys.platform != "win32" else f'"{exe}"', *parts[1:]])
    open_terminal(command, f"{LABEL[name]} 로그인")
