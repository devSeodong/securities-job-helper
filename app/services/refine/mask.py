"""F-03 개인정보 가리기.

AI 에 보내는 텍스트(chunks.text_clean)에서 연락처·주민번호·주소·생년월일을 가린다.
원래 값은 양식 채우기용으로 profile_fields 에만 둔다.
"""

from __future__ import annotations

import re

RRN_RE = re.compile(r"(?<!\d)\d{6}\s?-\s?[1-4]\d{6}(?!\d)")
# 메일은 영문·숫자로만. 표 칸이 띄어쓰기 없이 붙어도(「이메일abc@x.com010-…」) 앞 칸 이름·뒤 번호를 먹지 않게
EMAIL_RE = re.compile(r"(?<![A-Za-z0-9._%+-])[A-Za-z0-9][A-Za-z0-9._%+-]*@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}(?![A-Za-z])")
# 구분 기호가 있으면 뒤에 숫자가 붙어도(우편번호 등) 번호로 본다. 기호가 없으면 앞뒤가 숫자가 아니어야 한다
MOBILE_RE = re.compile(r"(?<!\d)01[016789](?:([-.\s])\d{3,4}\1\d{4}|\d{7,8}(?!\d))")
PHONE_RE = re.compile(r"(?<!\d)0(?:2|[3-6][1-5]|70)[-.\s)]\s?\d{3,4}[-.\s]\d{4}(?!\d)")

ADDRESS_RE = re.compile(
    r"(?:서울|부산|대구|인천|광주|대전|울산|세종|경기|강원|충청|충북|충남|전라|전북|전남|경상|경북|경남|제주)"
    r"[가-힣]*\s+[가-힣]+(?:시|군|구)(?:\s+[가-힣]+(?:구|시|군))?"
    r"(?:\s+[가-힣0-9]+(?:로|길|동|읍|면|리))+(?:\s*\d+(?:-\d+)?(?:번길\s*\d+)?)?"
    r"(?:\s*,?\s*(?:[A-Za-z]{1,3}|\d{1,5}(?:-\d{1,4})?)\s?(?:동|호|층)(?![가-힣])){0,3}"
)

PATTERNS: list[tuple[str, re.Pattern]] = [
    ("[주민번호]", RRN_RE),
    ("[휴대폰]", MOBILE_RE),     # 번호를 먼저 가려야 번호 뒤에 붙은 메일 주소만 메일로 잡힌다
    ("[이메일]", EMAIL_RE),
    ("[전화번호]", PHONE_RE),
    ("[주소]", ADDRESS_RE),
]

LABELLED: list[tuple[str, re.Pattern]] = [
    ("[생년월일]", re.compile(r"(생년월일\s*[:：]?\s*)(\d{4}\s*[년./-]\s*\d{1,2}\s*[월./-]\s*\d{1,2}\s*일?)")),
]


def mask_text(text: str, names: list[str] | tuple[str, ...] = ()) -> tuple[str, bool]:
    """가린 텍스트와 가린 것이 있었는지를 돌려준다. names 는 지원자 이름(기본 정보에서 찾은 값)."""
    changed = False
    for name in names:
        if len(name) >= 2:
            n = text.count(name)
            if n:
                text = text.replace(name, "[이름]")
                changed = True
    for label, pattern in LABELLED:
        text, n = pattern.subn(lambda m: m.group(1) + label, text)
        changed |= n > 0
    for label, pattern in PATTERNS:
        text, n = pattern.subn(label, text)
        changed |= n > 0
    return text, changed
