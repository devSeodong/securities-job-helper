"""이름 뒤 조사(은/는·이/가·을/를·과/와·으로/로)를 앞 글자 받침에 맞춘다. 회사·칸 이름처럼 바뀌는 낱말 뒤에 쓴다."""

from __future__ import annotations

PAIRS = {"은": ("은", "는"), "는": ("은", "는"), "이": ("이", "가"), "가": ("이", "가"), "을": ("을", "를"), "를": ("을", "를"),
         "과": ("과", "와"), "와": ("과", "와"), "으로": ("으로", "로"), "로": ("으로", "로")}
_LATIN = set("lmnr")             # 엘·엠·엔·알 처럼 받침으로 끝나는 영문 글자
_DIGIT = set("013678")           # 영·일·삼·육·칠·팔


def _tail(word: str) -> int | None:
    """끝 글자 받침 번호(0 = 없음, 8 = ㄹ). 모르면 None."""
    for ch in reversed((word or "").strip()):
        if ch in ")」』]'\" ":
            continue
        if "가" <= ch <= "힣":
            return (ord(ch) - 0xAC00) % 28
        if ch.isdigit():
            return 8 if ch in "178" else (1 if ch in _DIGIT else 0)
        if ch.isascii() and ch.isalpha():
            c = ch.lower()
            return 8 if c in "lr" else (1 if c in _LATIN else 0)
        return None
    return None


def josa(word: str, p: str) -> str:
    """josa("삼성전자", "은") → 「는」. 받침을 모르면 「은(는)」처럼 둘 다."""
    a, b = PAIRS[p]
    t = _tail(word)
    if t is None:
        return f"{a}({b})"
    if a == "으로":
        return b if t in (0, 8) else a
    return a if t else b


def attach(word: str, p: str) -> str:
    return f"{word}{josa(word, p)}"
