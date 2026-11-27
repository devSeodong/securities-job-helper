"""AI 연결: 동생 PC 에 깔린 공식 CLI 를 불러 쓴다.

- Claude: Claude Code(`claude -p`). 동생이 자기 Claude 구독으로 직접 로그인한다.
- Gemini: Gemini CLI(`gemini`). 동생이 자기 구글 계정(Google AI Pro 등)으로 직접 로그인한다.
- GPT: 설계상 자리만 둔다(구독 추가 시 연결).

앱은 로그인 정보·토큰을 받거나 보관하지 않는다. 공식 프로그램에 가린 글(text_clean)만 넘기고 답만 받는다.
(Claude 약관: 외부 앱이 claude.ai 로그인을 받거나 토큰을 중계하는 것은 금지,
 본인이 본인 구독으로 공식 Claude Code 를 쓰는 것은 허용 — code.claude.com/docs/en/legal-and-compliance)

CLI 는 빈 임시 폴더에서, 도구 없이 실행한다. 글만 읽고 글로 답하게 해서 PC 의 다른 파일을 건드리지 못하게 한다.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
from dataclasses import dataclass, field
from typing import Protocol

TIMEOUT = 300


class LLMError(Exception):
    """AI 호출 실패. 메시지는 화면에 그대로 보여 준다."""


@dataclass
class Reply:
    text: str
    input_tokens: int = 0
    output_tokens: int = 0
    cached_tokens: int = 0
    raw: dict = field(default_factory=dict)


class Provider(Protocol):
    name: str    # claude | gemini | gpt | fake
    model: str

    def available(self) -> tuple[bool, str | None]: ...

    def run(self, prompt: str) -> Reply: ...


def _run_cli(cmd: list[str], prompt: str) -> subprocess.CompletedProcess:
    with tempfile.TemporaryDirectory(prefix="sjh-ai-") as empty:
        try:
            return subprocess.run(
                cmd, input=prompt, capture_output=True, text=True, encoding="utf-8",
                cwd=empty, timeout=TIMEOUT, env=os.environ.copy(),
            )
        except subprocess.TimeoutExpired as e:
            raise LLMError("AI 답이 5분 넘게 오지 않았어요. 잠시 뒤 다시 시도해 주세요.") from e
        except OSError as e:
            raise LLMError(f"AI 프로그램을 실행하지 못했어요: {e}") from e


def _json_tail(stdout: str) -> dict:
    """CLI 가 앞에 안내 문구를 찍는 경우가 있어 마지막 JSON 객체를 찾는다."""
    stdout = stdout.strip()
    for start in [0] + [i for i, ch in enumerate(stdout) if ch == "{"]:
        try:
            return json.loads(stdout[start:])
        except json.JSONDecodeError:
            continue
    raise LLMError("AI 프로그램의 답을 읽지 못했어요.")


class ClaudeCli:
    name = "claude"

    def __init__(self, model: str = ""):
        self.model = model or "default"
        self._model_flag = model

    def available(self) -> tuple[bool, str | None]:
        if not shutil.which("claude"):
            return False, "Claude Code가 설치되지 않았어요."
        return True, None

    def run(self, prompt: str) -> Reply:
        exe = shutil.which("claude")
        if not exe:
            raise LLMError("Claude Code가 설치되지 않았어요.")
        cmd = [exe, "-p", "--output-format", "json", "--tools", "", "--strict-mcp-config"]
        if self._model_flag:
            cmd += ["--model", self._model_flag]
        proc = _run_cli(cmd, prompt)
        data = _json_tail(proc.stdout) if proc.stdout.strip() else {}
        if proc.returncode != 0 or data.get("is_error"):
            msg = data.get("result") or proc.stderr.strip() or "알 수 없는 오류"
            if "login" in msg.lower() or "auth" in msg.lower():
                raise LLMError("Claude에 로그인이 필요해요. 설정에서 「Claude 로그인」을 눌러 주세요.")
            raise LLMError(f"Claude가 답하지 못했어요: {msg[:200]}")
        usage = data.get("usage") or {}
        return Reply(
            text=data.get("result", ""),
            input_tokens=int(usage.get("input_tokens", 0)) + int(usage.get("cache_creation_input_tokens", 0)),
            output_tokens=int(usage.get("output_tokens", 0)),
            cached_tokens=int(usage.get("cache_read_input_tokens", 0)),
            raw={k: data.get(k) for k in ("session_id", "num_turns", "duration_ms")},
        )


class GeminiCli:
    name = "gemini"

    def __init__(self, model: str = ""):
        self.model = model or "default"
        self._model_flag = model

    def available(self) -> tuple[bool, str | None]:
        if not shutil.which("gemini"):
            return False, "Gemini CLI가 설치되지 않았어요."
        return True, None

    def run(self, prompt: str) -> Reply:
        exe = shutil.which("gemini")
        if not exe:
            raise LLMError("Gemini CLI가 설치되지 않았어요.")
        cmd = [exe, "--output-format", "json"]
        if self._model_flag:
            cmd += ["--model", self._model_flag]
        proc = _run_cli(cmd, prompt)
        data = _json_tail(proc.stdout) if proc.stdout.strip() else {}
        err = data.get("error")
        if proc.returncode != 0 or err:
            msg = (err or {}).get("message") if isinstance(err, dict) else (err or proc.stderr.strip())
            msg = msg or "알 수 없는 오류"
            if "auth" in msg.lower() or "login" in msg.lower():
                raise LLMError("Gemini에 로그인이 필요해요. 설정에서 「Gemini 로그인」을 눌러 주세요.")
            raise LLMError(f"Gemini가 답하지 못했어요: {msg[:200]}")
        tokens = _gemini_tokens(data.get("stats") or {})
        return Reply(text=data.get("response", ""), **tokens)


def _gemini_tokens(stats: dict) -> dict:
    out = {"input_tokens": 0, "output_tokens": 0, "cached_tokens": 0}
    for m in (stats.get("models") or {}).values():
        t = m.get("tokens") or {}
        out["input_tokens"] += int(t.get("prompt", 0))
        out["output_tokens"] += int(t.get("candidates", 0))
        out["cached_tokens"] += int(t.get("cached", 0))
    return out


PROVIDERS = {"claude": ClaudeCli, "gemini": GeminiCli}
