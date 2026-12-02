"""AI 설명 글(총평·지적 이유·반박·배분 이유)을 가벼운 마크다운으로 그린다.

굵게(**), 기울임(*), 코드(`), 목록(- · * · 1.), 제목(#), 가름줄(---), 링크([글](https://…)), 인용(>), 줄바꿈만. 나머지는 글자 그대로 둔다.
모든 글을 먼저 이스케이프하므로 AI 답에 HTML 이 섞여도 실행되지 않는다.
자소서 본문·고친 문장에는 쓰지 않는다(지원서에 그대로 붙여 넣는 글이라 기호가 섞이면 안 된다).
"""

from __future__ import annotations

import re

from markupsafe import Markup, escape

_BOLD = re.compile(r"\*\*(.+?)\*\*")
_ITALIC = re.compile(r"(?<![\*\w])\*(?!\s)(.+?)(?<!\s)\*(?![\*\w])")
_CODE = re.compile(r"`([^`]+)`")
_LINK = re.compile(r"\[([^\]]+)\]\((https?://[^)\s]+)\)")
_UL = re.compile(r"^\s*[-*•]\s+(.*)$")
_OL = re.compile(r"^\s*\d+[.)]\s+(.*)$")
_H = re.compile(r"^\s*(#{1,4})\s+(.*)$")
_QUOTE = re.compile(r"^\s*>\s?(.*)$")
_RULE = re.compile(r"^\s*(-{3,}|\*{3,})\s*$")


def _inline(s: str) -> str:
    s = str(escape(s))
    s = _CODE.sub(r"<code>\1</code>", s)
    s = _LINK.sub(r'<a class="link" href="\2" target="_blank" rel="noopener">\1</a>', s)
    s = _BOLD.sub(r"<strong>\1</strong>", s)
    s = _ITALIC.sub(r"<em>\1</em>", s)
    return s


def md(text) -> Markup:
    if not text:
        return Markup("")
    out, lst, para = [], None, []

    def flush_para():
        if para:
            out.append("<p>" + "<br>".join(_inline(x) for x in para) + "</p>")
            para.clear()

    def close_list():
        nonlocal lst
        if lst:
            out.append(f"</{lst}>")
            lst = None

    for line in str(text).splitlines():
        m_q = _QUOTE.match(line)
        if m_q:
            flush_para()
            close_list()
            out.append(f"<blockquote>{_inline(m_q.group(1))}</blockquote>")
            continue
        m_h = _H.match(line)
        if m_h or _RULE.match(line):
            flush_para()
            close_list()
            out.append(f'<p class="md-h md-h{len(m_h.group(1))}">{_inline(m_h.group(2))}</p>' if m_h else "<hr>")
            continue
        m_ul, m_ol = _UL.match(line), _OL.match(line)
        kind = "ul" if m_ul else "ol" if m_ol else None
        if kind:
            flush_para()
            if lst != kind:
                close_list()
                out.append(f"<{kind}>")
                lst = kind
            out.append(f"<li>{_inline((m_ul or m_ol).group(1))}</li>")
        elif not line.strip():
            flush_para()
            close_list()
        else:
            close_list()
            para.append(line.strip())
    flush_para()
    close_list()
    html = "".join(out)
    # 한 문단짜리는 <p> 없이 써서 줄 안에 넣을 수 있게
    if html.startswith("<p>") and html.count("<p>") == 1 and html.endswith("</p>"):
        return Markup(f'<span class="md">{html[3:-4]}</span>')
    return Markup(f'<div class="md">{html}</div>')
