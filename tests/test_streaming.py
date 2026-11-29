"""CLI 스트리밍 줄 읽기, 마크다운 그리기."""

import json

import pytest

from app.routes.markdown import md
from app.services.llm.providers import LLMError, claude_stream, gemini_stream
from app.services.postings.essays import plain


def _lines(*evs):
    return [json.dumps(e, ensure_ascii=False) + "\n" for e in evs]


def test_claude_stream_json():
    seen = []
    lines = ["안내 문구\n"] + _lines(
        {"type": "system", "subtype": "init"},
        {"type": "stream_event", "event": {"type": "content_block_delta", "delta": {"type": "text_delta", "text": '{"issues": ['}}},
        {"type": "stream_event", "event": {"type": "content_block_delta", "delta": {"type": "text_delta", "text": "]}"}}},
        {"type": "result", "result": '{"issues": []}', "usage": {"input_tokens": 10, "cache_read_input_tokens": 4, "output_tokens": 3}})
    r = claude_stream(lines, seen.append)
    assert seen == ['{"issues": [', '{"issues": []}'] and r.text == '{"issues": []}'
    assert (r.input_tokens, r.cached_tokens, r.output_tokens) == (10, 4, 3)
    with pytest.raises(LLMError, match="로그인"):
        claude_stream(_lines({"type": "result", "is_error": True, "result": "Not logged in"}), seen.append)
    assert claude_stream(["깨진 줄\n"], seen.append) is None


def test_gemini_stream_json():
    seen = []
    r = gemini_stream(_lines({"type": "init"}, {"type": "message", "role": "user", "content": "질문"},
                             {"type": "message", "role": "assistant", "content": "{\"a\":", "delta": True},
                             {"type": "message", "role": "assistant", "content": " 1}", "delta": True},
                             {"type": "result", "status": "success", "stats": {"input_tokens": 7, "output_tokens": 2}}),
                      seen.append)
    assert seen[-1] == '{"a": 1}' and r.text == '{"a": 1}' and r.input_tokens == 7
    with pytest.raises(LLMError):
        gemini_stream(_lines({"type": "error", "message": "quota"}), seen.append)


def test_markdown_light_and_safe():
    h = str(md("**구체성**이 약해요.\n- 숫자 없음\n- *행동* 없음\n<script>alert(1)</script>"))
    assert "<strong>구체성</strong>" in h and "<li><em>행동</em> 없음</li>" in h
    assert "<script>" not in h and "&lt;script&gt;" in h
    assert str(md("한 줄이에요")) == '<span class="md">한 줄이에요</span>'
    assert str(md(None)) == ""


def test_plain_strips_markdown_for_essays():
    assert plain("**매출 구성**을 기준으로 `PER` 을 다시 봤습니다.") == "매출 구성을 기준으로 PER 을 다시 봤습니다."
    assert plain("- 첫 문장입니다.") == "첫 문장입니다."
    assert plain("3*4=12 처럼 쓰인 숫자는 둡니다.") == "3*4=12 처럼 쓰인 숫자는 둡니다."
