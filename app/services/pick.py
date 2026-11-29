"""폴더 고르기 창. 앱은 동생 PC 에서 도니까 그 PC 의 기본 폴더 선택 창을 띄운다.

윈도우: PowerShell 의 FolderBrowserDialog(맨 앞에 뜨게), 맥: Finder 「choose folder」, 리눅스: zenity.
고른 경로(문자열), 취소하면 "", 창을 못 띄우면 None.
"""

from __future__ import annotations

import shutil
import subprocess
import sys

PROMPT = "취업 준비 자료가 있는 폴더를 골라 주세요"
TIMEOUT = 600

_WIN = (
    "[Console]::OutputEncoding=[Text.Encoding]::UTF8;"
    "Add-Type -AssemblyName System.Windows.Forms;"
    "$o=New-Object System.Windows.Forms.Form; $o.TopMost=$true;"
    "$d=New-Object System.Windows.Forms.FolderBrowserDialog;"
    f"$d.Description='{PROMPT}'; $d.ShowNewFolderButton=$false;"
    "if($d.ShowDialog($o) -eq 'OK'){{ $d.SelectedPath }}".replace("{{", "{").replace("}}", "}")
)


def _command() -> list[str] | None:
    if sys.platform.startswith("win"):
        return ["powershell", "-NoProfile", "-STA", "-Command", _WIN]
    if sys.platform == "darwin":
        return ["osascript", "-e", f'POSIX path of (choose folder with prompt "{PROMPT}")']
    if shutil.which("zenity"):
        return ["zenity", "--file-selection", "--directory", f"--title={PROMPT}"]
    return None


def pick_folder(run=subprocess.run) -> str | None:
    cmd = _command()
    if cmd is None:
        return None
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        r = run(cmd, capture_output=True, text=True, encoding="utf-8", timeout=TIMEOUT, creationflags=flags)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if r.returncode != 0:      # 취소(맥은 -128, zenity 는 1)
        return ""
    return (r.stdout or "").strip().rstrip("/\\") or ""
