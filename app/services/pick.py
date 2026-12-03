"""폴더 고르기 창. 앱은 동생 PC 에서 도니까 그 PC 의 기본 폴더 선택 창을 띄운다.

윈도우: PowerShell 의 FolderBrowserDialog(브라우저 앞에 뜨고 작업 표시줄에도 보이게), 맥: Finder 「choose folder」, 리눅스: zenity.
고른 경로(문자열), 취소하면 "", 창을 못 띄우면 None.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
import threading

PROMPT = "취업 준비 자료가 있는 폴더를 골라 주세요"
TIMEOUT = 600
BUSY = "busy"                      # 창이 이미 떠 있음(두 번 누름): 하나 더 열지 않는다
_OPEN = threading.Lock()

# 앱은 화면 없이 뒤에서 도는 프로세스라, 그냥 띄우면 윈도우가 창을 브라우저 뒤로 보낸다(초점 뺏기 막기).
# 그래서 ① 작업 표시줄에 보이는 작은 주인 창을 화면 밖에 띄우고 ② Alt 키를 한 번 누른 것처럼 해서
# 앞으로 가져올 권한을 얻은 뒤 ③ 주인 창을 맨 앞으로 올리고 그 위에 폴더 선택 창을 띄운다.
_WIN = (
    "[Console]::OutputEncoding=[Text.Encoding]::UTF8;"
    "Add-Type -AssemblyName System.Windows.Forms;"
    "Add-Type -Name W -Namespace S -MemberDefinition '"
    "[DllImport(\"user32.dll\")] public static extern bool SetForegroundWindow(IntPtr h);"
    "[DllImport(\"user32.dll\")] public static extern void keybd_event(byte k, byte s, uint f, UIntPtr e);';"
    "$o=New-Object System.Windows.Forms.Form;"
    f"$o.Text='{PROMPT}'; $o.TopMost=$true; $o.ShowInTaskbar=$true;"
    "$o.StartPosition='Manual'; $o.Location=New-Object System.Drawing.Point(-3000,-3000);"
    "$o.Size=New-Object System.Drawing.Size(1,1); $o.Show();"
    "[S.W]::keybd_event(0x12,0,0,[UIntPtr]::Zero); [S.W]::keybd_event(0x12,0,2,[UIntPtr]::Zero);"
    "[void][S.W]::SetForegroundWindow($o.Handle); $o.Activate();"
    "$d=New-Object System.Windows.Forms.FolderBrowserDialog;"
    f"$d.Description='{PROMPT}'; $d.ShowNewFolderButton=$false;"
    "$r=$d.ShowDialog($o); $o.Close();"
    "if($r -eq 'OK'){ $d.SelectedPath }"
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
    if not _OPEN.acquire(blocking=False):
        return BUSY
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        r = run(cmd, capture_output=True, text=True, encoding="utf-8", timeout=TIMEOUT, creationflags=flags)
    except (OSError, subprocess.TimeoutExpired):
        return None
    finally:
        _OPEN.release()
    if r.returncode != 0:      # 취소(맥은 -128, zenity 는 1)
        return ""
    return (r.stdout or "").strip().rstrip("/\\") or ""
