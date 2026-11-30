"""ChatGPT 연결: Codex CLI(`codex exec --json`)를 ChatGPT 계정 로그인으로만 쓴다. 가짜 codex 만 쓴다."""

import json
import os
import stat
import sys

import pytest

from app.services.llm import connect, providers
from app.services.llm.providers import CodexCli, LLMError, codex_stream

EVENTS = [
    {"type": "thread.started", "thread_id": "t1"},
    {"type": "turn.started"},
    {"type": "error", "message": "Reconnecting... 1/5"},
    {"type": "item.completed", "item": {"id": "item_0", "type": "reasoning", "text": "생각"}},
    {"type": "item.completed", "item": {"id": "item_1", "type": "agent_message", "text": '{"ok": true}'}},
    {"type": "turn.completed", "usage": {"input_tokens": 120, "cached_input_tokens": 20, "output_tokens": 7}},
]


def _lines(evs):
    return [json.dumps(e, ensure_ascii=False) for e in evs]


def test_stream_reads_answer_and_usage():
    seen = []
    r = codex_stream(_lines(EVENTS), seen.append)
    assert r.text == '{"ok": true}' and seen[-1] == '{"ok": true}'
    assert (r.input_tokens, r.cached_tokens, r.output_tokens) == (100, 20, 7)


def test_stream_failures():
    with pytest.raises(LLMError, match="로그인"):
        codex_stream(_lines([{"type": "turn.failed", "error": {"message": "401 Unauthorized: not logged in"}}]), print)
    with pytest.raises(LLMError, match="ChatGPT가 답하지 못했어요"):
        codex_stream(_lines([{"type": "turn.started"}, {"type": "error", "message": "stream disconnected"}]), print)


def _fake_codex(tmp_path, monkeypatch, status_out: str, status_rc: int = 0):
    """`codex login status` 와 `codex exec --json -` 을 흉내 내는 작은 실행 파일."""
    d = tmp_path / "bin"
    d.mkdir()
    script = d / "codex_fake.py"
    script.write_text(
        "import sys, json\n"
        "a = sys.argv[1:]\n"
        f"if a[:2] == ['login', 'status']:\n    print({status_out!r}, file=sys.stderr); sys.exit({status_rc})\n"
        "assert a[0] == 'exec' and '--json' in a and '--sandbox' in a and a[-1] == '-'\n"
        "prompt = sys.stdin.read()\n"
        f"for e in {EVENTS!r}:\n"
        "    if e.get('item', {}).get('type') == 'agent_message': e['item']['text'] = 'echo:' + prompt\n"
        "    print(json.dumps(e))\n", encoding="utf-8")
    if sys.platform == "win32":
        exe = d / "codex.bat"
        exe.write_text(f'@"{sys.executable}" "{script}" %*\n')
    else:
        exe = d / "codex"
        exe.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{script}" "$@"\n')
        exe.chmod(exe.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("PATH", str(d) + os.pathsep + os.environ.get("PATH", ""))
    connect.forget()


def test_chatgpt_login_runs_codex(tmp_path, monkeypatch):
    _fake_codex(tmp_path, monkeypatch, "Logged in using ChatGPT")
    st = connect.status("gpt")
    assert st.installed and st.logged_in
    p = CodexCli()
    assert p.available() == (True, None)
    assert p.run("안녕").text == "echo:안녕"
    assert p.run_stream("둘", lambda _t: None).text == "echo:둘"
    assert providers.PROVIDERS["gpt"] is CodexCli


def test_api_key_login_is_not_used(tmp_path, monkeypatch):
    _fake_codex(tmp_path, monkeypatch, "Logged in using an API key - sk-fake***1234")
    st = connect.status("gpt")
    assert not st.logged_in and "API 키" in st.note and "sk-" not in st.note
    assert CodexCli().available()[0] is False


def test_not_logged_in(tmp_path, monkeypatch):
    _fake_codex(tmp_path, monkeypatch, "Not logged in", 1)
    assert connect.status("gpt").note == "로그인이 필요해요."


def test_settings_offers_chatgpt(client):
    page = client.get("/settings").text
    assert 'action="/settings/ai/gpt/' in page and 'value="gpt"' in page
    assert "자리만 있어요" not in page
