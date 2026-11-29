"""F-15 HWP 양식: HWPX 로 바꿔서 기존 HWPX 채우기를 그대로 쓴다.

바꾸는 도구는 kordoc(MIT) `to-hwpx`(--engine auto: 한/글이 깔려 있으면 한/글 자체 저장, 없으면 kordoc 이 서식 그대로).
kordoc 은 PC 에 깔린 것(`kordoc` 명령) 또는 환경 변수 SJH_KORDOC 로 찾는다. 없으면 HWPX 로 저장해 올리게 안내한다.
작성본은 HWPX 로 남는다(한글 2014 이상에서 열리고, 한글에서 HWP 로 다시 저장할 수 있다).
"""

from __future__ import annotations

import os
import shlex
import shutil
import subprocess
from pathlib import Path

from app.services.forms.doc import FormError

NEED = ("HWP 양식을 바로 채우려면 변환 도구(kordoc)가 필요해요. 지금은 한글에서 「다른 이름으로 저장 → HWPX」로 저장해서 올려 주세요.")


def kordoc_cmd() -> list[str] | None:
    if env := os.environ.get("SJH_KORDOC"):
        return shlex.split(env, posix=os.name != "nt")
    exe = shutil.which("kordoc")
    return [exe] if exe else None


def available() -> bool:
    return kordoc_cmd() is not None


def to_hwpx(src: Path, dst: Path, timeout: int = 120) -> None:
    cmd = kordoc_cmd()
    if cmd is None:
        raise FormError(NEED)
    dst.unlink(missing_ok=True)
    try:
        r = subprocess.run([*cmd, "to-hwpx", str(src), "-o", str(dst), "--engine", "auto"],
                           capture_output=True, text=True, timeout=timeout,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.TimeoutExpired) as e:
        raise FormError(f"HWP 양식을 HWPX 로 바꾸지 못했어요. {NEED[NEED.index('지금은'):]}") from e
    if r.returncode != 0 or not dst.exists() or dst.stat().st_size == 0:
        detail = (r.stderr or r.stdout or "").strip().splitlines()[-1:] or [""]
        if "암호" in detail[0]:
            raise FormError("암호가 걸린 HWP 양식이에요. 한글에서 암호를 풀고 다시 올려 주세요.")
        raise FormError(f"HWP 양식을 HWPX 로 바꾸지 못했어요. {NEED[NEED.index('지금은'):]}")
