"""AI 연결: 동생 PC 에 깔린 공식 CLI 를 불러 쓴다.

- Claude: Claude Code(`claude -p`). 동생이 자기 Claude 구독으로 직접 로그인한다.
- Gemini: Gemini CLI(`gemini`). 동생이 자기 구글 계정(Google AI Pro 등)으로 직접 로그인한다.
- GPT: Codex CLI(`codex exec`). 동생이 자기 ChatGPT 계정으로 직접 로그인한다(`codex login`). API 키 로그인은 쓰지 않는다.

앱은 로그인 정보·토큰을 받거나 보관하지 않는다. 공식 프로그램에 가린 글(text_clean)만 넘기고 답만 받는다.
(Claude 약관: 외부 앱이 claude.ai 로그인을 받거나 토큰을 중계하는 것은 금지,
 본인이 본인 구독으로 공식 Claude Code 를 쓰는 것은 허용 — code.claude.com/docs/en/legal-and-compliance)

CLI 는 빈 임시 폴더에서, 도구 없이 실행한다. 글만 읽고 글로 답하게 해서 PC 의 다른 파일을 건드리지 못하게 한다.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import tempfile
import threading
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from typing import Protocol

from app.services.llm.cli_path import which

TIMEOUT = 300


class LLMError(Exception):
    """AI 호출 실패. 메시지는 화면에 그대로 보여 준다."""


class LLMTimeout(LLMError):
    """AI 답이 기다리는 시간 안에 오지 않음. 보낸 양을 줄여 다시 부를 수 있다(장부 정리)."""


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


# 앱을 끌 때 돌고 있는 AI 프로그램도 같이 끈다(남으면 앱이 몇 분씩 안 꺼진다)
RUNNING: set[subprocess.Popen] = set()


def kill_running() -> int:
    n = 0
    for proc in list(RUNNING):
        if proc.poll() is None:
            proc.kill()
            n += 1
    return n


def _run_cli(cmd: list[str], prompt: str, timeout: int | None = None) -> subprocess.CompletedProcess:
    with tempfile.TemporaryDirectory(prefix="sjh-ai-") as empty:
        try:
            proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                    text=True, encoding="utf-8", cwd=empty, env=os.environ.copy())
        except OSError as e:
            raise LLMError(f"AI 프로그램을 실행하지 못했어요: {e}") from e
        RUNNING.add(proc)
        try:
            out, err = proc.communicate(prompt, timeout=timeout or TIMEOUT)
        except subprocess.TimeoutExpired as e:
            proc.kill()
            proc.communicate()
            raise LLMTimeout(f"AI 답이 {(timeout or TIMEOUT) // 60}분 넘게 오지 않았어요. 잠시 뒤 다시 시도해 주세요.") from e
        finally:
            RUNNING.discard(proc)
        return subprocess.CompletedProcess(cmd, proc.returncode, out, err)


def _needs_login(msg: str) -> bool:
    return bool(re.search(r"log(ged)?[ -]?in|auth|credential|api key", msg, re.I))


def _stream_cli(cmd: list[str], prompt: str, handle: Callable[[Iterable[str]], Reply]) -> Reply:
    """CLI 를 띄우고 stdout 을 한 줄씩 handle 에 넘긴다(스트리밍). 5분이 넘으면 끈다."""
    with tempfile.TemporaryDirectory(prefix="sjh-ai-") as empty:
        try:
            proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                    text=True, encoding="utf-8", errors="replace", cwd=empty, env=os.environ.copy())
        except OSError as e:
            raise LLMError(f"AI 프로그램을 실행하지 못했어요: {e}") from e
        RUNNING.add(proc)
        timer = threading.Timer(TIMEOUT, proc.kill)
        timer.start()
        err: list[str] = []
        t_err = threading.Thread(target=lambda: err.append(proc.stderr.read()), daemon=True)
        t_err.start()
        try:
            proc.stdin.write(prompt)
            proc.stdin.close()
            reply = handle(proc.stdout)
            proc.wait()
        finally:
            timer.cancel()
            RUNNING.discard(proc)
            if proc.poll() is None:
                proc.kill()
        t_err.join(timeout=2)
        if proc.returncode == -9 or (proc.returncode and proc.returncode < 0):
            raise LLMTimeout("AI 답이 5분 넘게 오지 않았어요. 잠시 뒤 다시 시도해 주세요.")
        if reply is None:
            raise LLMError("AI 프로그램의 답을 읽지 못했어요. " + "".join(err).strip()[:200])
        return reply


def claude_stream(lines: Iterable[str], on_text: Callable[[str], None]) -> Reply | None:
    """`claude -p --output-format stream-json --include-partial-messages` 의 줄들.
    글 조각(text_delta)마다 지금까지 쌓인 글을 on_text 로 알리고, 마지막 result 줄로 답을 만든다."""
    buf = []
    for line in lines:
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            ev = json.loads(line)
        except json.JSONDecodeError:
            continue
        if ev.get("type") == "stream_event":
            d = (ev.get("event") or {}).get("delta") or {}
            if d.get("type") == "text_delta" and d.get("text"):
                buf.append(d["text"])
                on_text("".join(buf))
        elif ev.get("type") == "result":
            if ev.get("is_error"):
                msg = str(ev.get("result") or "알 수 없는 오류")
                if _needs_login(msg):
                    raise LLMError("Claude에 로그인이 필요해요. 설정에서 「Claude 로그인」을 눌러 주세요.")
                raise LLMError(f"Claude가 답하지 못했어요: {msg[:200]}")
            usage = ev.get("usage") or {}
            return Reply(
                text=ev.get("result") or "".join(buf),
                input_tokens=int(usage.get("input_tokens", 0)) + int(usage.get("cache_creation_input_tokens", 0)),
                output_tokens=int(usage.get("output_tokens", 0)),
                cached_tokens=int(usage.get("cache_read_input_tokens", 0)),
            )
    return None


def gemini_stream(lines: Iterable[str], on_text: Callable[[str], None]) -> Reply | None:
    """`gemini --output-format stream-json` 의 줄들(init·message·result·error)."""
    buf = []
    for line in lines:
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            ev = json.loads(line)
        except json.JSONDecodeError:
            continue
        kind = ev.get("type")
        if kind == "message" and ev.get("role") == "assistant" and ev.get("content"):
            if ev.get("delta", True):
                buf.append(ev["content"])
            else:
                buf = [ev["content"]]
            on_text("".join(buf))
        elif kind == "error":
            msg = str(ev.get("message") or ev.get("error") or "알 수 없는 오류")
            if _needs_login(msg):
                raise LLMError("Gemini에 로그인이 필요해요. 설정에서 「Gemini 로그인」을 눌러 주세요.")
            raise LLMError(f"Gemini가 답하지 못했어요: {msg[:200]}")
        elif kind == "result":
            st = ev.get("stats") or {}
            if st.get("status") == "error" or ev.get("status") == "error":
                raise LLMError("Gemini가 답하지 못했어요.")
            return Reply(text="".join(buf), input_tokens=int(st.get("input_tokens", 0) or 0),
                         output_tokens=int(st.get("output_tokens", 0) or 0), cached_tokens=int(st.get("cached", 0) or 0))
    return None


def codex_stream(lines: Iterable[str], on_text: Callable[[str], None]) -> Reply | None:
    """`codex exec --json` 의 줄들(thread.started·turn.started·item.*·turn.completed·turn.failed·error).
    답은 agent_message 항목의 글, 사용량은 turn.completed. 「error」 줄은 다시 잇는 중 안내라 답이 끝내 없을 때만 오류로 본다."""
    texts: dict[str, str] = {}
    order: list[str] = []
    last_err = ""
    for line in lines:
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            ev = json.loads(line)
        except json.JSONDecodeError:
            continue
        kind = ev.get("type")
        if kind in ("item.started", "item.updated", "item.completed"):
            item = ev.get("item") or {}
            if item.get("type") == "agent_message" and isinstance(item.get("text"), str):
                key = str(item.get("id") or len(order))
                if key not in texts:
                    order.append(key)
                texts[key] = item["text"]
                on_text("\n\n".join(texts[k] for k in order if texts[k]))
            elif item.get("type") == "error" and item.get("message"):
                last_err = str(item["message"])
        elif kind == "error":
            last_err = str(ev.get("message") or last_err)
        elif kind == "turn.failed":
            msg = str((ev.get("error") or {}).get("message") or last_err or "알 수 없는 오류")
            if _needs_login(msg):
                raise LLMError("ChatGPT에 로그인이 필요해요. 설정에서 「ChatGPT 로그인」을 눌러 주세요.")
            raise LLMError(f"ChatGPT가 답하지 못했어요: {msg[:200]}")
        elif kind == "turn.completed":
            usage = ev.get("usage") or {}
            text = texts[order[-1]] if order else ""
            cached = int(usage.get("cached_input_tokens", 0) or 0)
            return Reply(text=text, input_tokens=max(0, int(usage.get("input_tokens", 0) or 0) - cached),
                         output_tokens=int(usage.get("output_tokens", 0) or 0), cached_tokens=cached)
    if last_err:
        if _needs_login(last_err):
            raise LLMError("ChatGPT에 로그인이 필요해요. 설정에서 「ChatGPT 로그인」을 눌러 주세요.")
        raise LLMError(f"ChatGPT가 답하지 못했어요: {last_err[:200]}")
    return None


def _json_tail(stdout: str) -> dict:
    """CLI 가 앞에 안내 문구를 찍는 경우가 있어 마지막 JSON 객체를 찾는다."""
    stdout = stdout.strip()
    for start in [0] + [i for i, ch in enumerate(stdout) if ch == "{"]:
        try:
            return json.loads(stdout[start:])
        except json.JSONDecodeError:
            continue
    raise LLMError("AI 프로그램의 답을 읽지 못했어요.")


# 「심층 웹 서치」(회사 분석)에서만 AI 가 직접 웹을 찾아 읽는다. 여러 번 찾아 읽어서 오래 걸린다
WEB_TIMEOUT = 15 * 60


class ClaudeCli:
    name = "claude"
    web = False   # True 면 웹 검색·읽기 도구만 켠다(회사 분석 심층 웹 서치)
    timeout: int | None = None   # 기다리는 시간(초). 없으면 TIMEOUT. 장부 정리처럼 답이 긴 일은 늘린다
    # 생각하는 양(low·medium·high …). 비우면 CLI 기본값. 자료를 옮겨 적는 일(장부)은 길게 생각할 필요가 없어서 줄인다
    effort: str = ""

    def __init__(self, model: str = ""):
        self.model = model or "default"
        self._model_flag = model

    def available(self) -> tuple[bool, str | None]:
        if not which("claude"):
            return False, "Claude Code가 설치되지 않았어요."
        return True, None

    def run(self, prompt: str) -> Reply:
        exe = which("claude")
        if not exe:
            raise LLMError("Claude Code가 설치되지 않았어요.")
        tools = "WebSearch,WebFetch" if self.web else ""
        cmd = [exe, "-p", "--output-format", "json", "--tools", tools, "--strict-mcp-config"]
        if self.web:
            cmd += ["--allowedTools", tools]
        if self._model_flag:
            cmd += ["--model", self._model_flag]
        proc = _run_cli(cmd + (["--effort", self.effort] if self.effort else []), prompt,
                        WEB_TIMEOUT if self.web else self.timeout)
        if self.effort and proc.returncode != 0 and "effort" in (proc.stderr or ""):   # 옛 CLI 는 --effort 를 모른다
            proc = _run_cli(cmd, prompt, WEB_TIMEOUT if self.web else self.timeout)
        data = _json_tail(proc.stdout) if proc.stdout.strip() else {}
        if proc.returncode != 0 or data.get("is_error"):
            msg = data.get("result") or proc.stderr.strip() or "알 수 없는 오류"
            if _needs_login(msg):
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


    def run_stream(self, prompt: str, on_text: Callable[[str], None]) -> Reply:
        """글자가 나오는 대로 on_text 로 알린다(모의 심사 실시간 화면)."""
        exe = which("claude")
        if not exe:
            raise LLMError("Claude Code가 설치되지 않았어요.")
        cmd = [exe, "-p", "--output-format", "stream-json", "--verbose", "--include-partial-messages",
               "--tools", "", "--strict-mcp-config"]
        if self._model_flag:
            cmd += ["--model", self._model_flag]
        return _stream_cli(cmd, prompt, lambda lines: claude_stream(lines, on_text))


class GeminiCli:
    name = "gemini"
    web = False   # Gemini CLI 는 웹 검색(google_web_search)이 기본 도구라 따로 켤 것은 없고 기다리는 시간만 늘린다
    timeout: int | None = None   # 기다리는 시간(초). 없으면 TIMEOUT. 장부 정리처럼 답이 긴 일은 늘린다

    def __init__(self, model: str = ""):
        self.model = model or "default"
        self._model_flag = model

    def available(self) -> tuple[bool, str | None]:
        if not which("gemini"):
            return False, "Gemini CLI가 설치되지 않았어요."
        return True, None

    def run(self, prompt: str) -> Reply:
        exe = which("gemini")
        if not exe:
            raise LLMError("Gemini CLI가 설치되지 않았어요.")
        cmd = [exe, "--output-format", "json"]
        if self._model_flag:
            cmd += ["--model", self._model_flag]
        proc = _run_cli(cmd + (["--effort", self.effort] if self.effort else []), prompt,
                        WEB_TIMEOUT if self.web else self.timeout)
        if self.effort and proc.returncode != 0 and "effort" in (proc.stderr or ""):   # 옛 CLI 는 --effort 를 모른다
            proc = _run_cli(cmd, prompt, WEB_TIMEOUT if self.web else self.timeout)
        data = _json_tail(proc.stdout) if proc.stdout.strip() else {}
        err = data.get("error")
        if proc.returncode != 0 or err:
            msg = (err or {}).get("message") if isinstance(err, dict) else (err or proc.stderr.strip())
            msg = msg or "알 수 없는 오류"
            if _needs_login(msg):
                raise LLMError("Gemini에 로그인이 필요해요. 설정에서 「Gemini 로그인」을 눌러 주세요.")
            raise LLMError(f"Gemini가 답하지 못했어요: {msg[:200]}")
        tokens = _gemini_tokens(data.get("stats") or {})
        return Reply(text=data.get("response", ""), **tokens)

    def run_stream(self, prompt: str, on_text: Callable[[str], None]) -> Reply:
        exe = which("gemini")
        if not exe:
            raise LLMError("Gemini CLI가 설치되지 않았어요.")
        cmd = [exe, "--output-format", "stream-json"]
        if self._model_flag:
            cmd += ["--model", self._model_flag]
        return _stream_cli(cmd, prompt, lambda lines: gemini_stream(lines, on_text))


def _gemini_tokens(stats: dict) -> dict:
    out = {"input_tokens": 0, "output_tokens": 0, "cached_tokens": 0}
    for m in (stats.get("models") or {}).values():
        t = m.get("tokens") or {}
        out["input_tokens"] += int(t.get("prompt", 0))
        out["output_tokens"] += int(t.get("candidates", 0))
        out["cached_tokens"] += int(t.get("cached", 0))
    return out


class CodexCli:
    """ChatGPT 구독으로 로그인한 Codex CLI. 빈 임시 폴더에서 읽기 전용, 기록을 남기지 않고, 사용자 설정(MCP 등)도 안 읽는다."""
    name = "gpt"
    web = False   # True 면 실시간 웹 검색(-c web_search="live")
    timeout: int | None = None   # 기다리는 시간(초). 없으면 TIMEOUT. 장부 정리처럼 답이 긴 일은 늘린다
    effort: str = ""             # 생각하는 양(low·medium·high). 비우면 CLI 기본값

    def __init__(self, model: str = ""):
        self.model = model or "default"
        self._model_flag = model

    def available(self) -> tuple[bool, str | None]:
        from app.services.llm import connect
        st = connect.status("gpt")
        return (True, None) if st.logged_in else (False, st.note)

    def _cmd(self) -> list[str]:
        exe = which("codex")
        if not exe:
            raise LLMError("Codex CLI가 설치되지 않았어요.")
        cmd = [exe, "exec", "--json", "--skip-git-repo-check", "--sandbox", "read-only", "--ephemeral",
               "--ignore-user-config", "--color", "never"]
        if self._model_flag:
            cmd += ["--model", self._model_flag]
        if self.web:
            cmd += ["-c", 'web_search="live"']
        if self.effort in ("low", "medium", "high"):
            cmd += ["-c", f'model_reasoning_effort="{self.effort}"']
        return cmd + ["-"]

    def run(self, prompt: str) -> Reply:
        proc = _run_cli(self._cmd(), prompt, WEB_TIMEOUT if self.web else self.timeout)
        try:
            reply = codex_stream(proc.stdout.splitlines(), lambda _t: None)
        except LLMError:
            raise
        if reply is None:
            msg = proc.stderr.strip()[-300:] or "알 수 없는 오류"
            if _needs_login(msg):
                raise LLMError("ChatGPT에 로그인이 필요해요. 설정에서 「ChatGPT 로그인」을 눌러 주세요.")
            raise LLMError(f"ChatGPT가 답하지 못했어요: {msg[:200]}")
        return reply

    def run_stream(self, prompt: str, on_text: Callable[[str], None]) -> Reply:
        return _stream_cli(self._cmd(), prompt, lambda lines: codex_stream(lines, on_text))


PROVIDERS = {"claude": ClaudeCli, "gemini": GeminiCli, "gpt": CodexCli}
