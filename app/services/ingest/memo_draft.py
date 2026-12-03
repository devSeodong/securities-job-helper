"""메모 → 경험 초안(F-26).

마구 적은 메모를 AI 1번으로 경험 틀(마크다운)에 맞춰 다시 쓴다. 결과는 메모 칸에 넣기만 하고,
동생이 고쳐서 「메모 저장」을 눌러야 폴더에 들어간다. 그 뒤는 다른 파일처럼 장부 정리가 읽는다.
메모에 없는 사실은 만들지 않고 「［모름］」으로 비워 둔다. 연락처·주민번호·주소는 가려서 보낸다.
"""

from __future__ import annotations

import re
import sqlite3

from app.services.llm import client
from app.services.profile.store import known_names
from app.services.refine.mask import mask_text

VERSION = "memo-draft-2"
MAX_CHARS = 8000
UNKNOWN = "［모름］"

PROMPT = """아래는 취업 준비생이 떠오르는 대로 적은 메모예요. 이력서·자소서에 쓸 수 있게 경험 초안(마크다운)으로 다시 정리해 주세요.

지킬 것
- 메모에 있는 사실만 써요. 날짜·숫자·이름·결과를 지어내거나 부풀리지 말아요.
- 메모에 있는 사실은 하나도 빼지 말아요. 틀에 안 맞는 내용은 「### 그 밖」에 그대로 둬요.
- 메모에 없어서 모르는 칸은 「{unknown}」 한 단어만 적어요.
- 경험이 여럿이면 경험마다 「## 」 묶음을 따로 만들어요. 경험이 아닌 내용(할 일, 느낀 점만 있는 글)도 「### 그 밖」에 남겨요.
- 문장은 짧은 해요체나 명사형으로. 꾸밈말 없이.
- [가림] 같은 가린 표시는 그대로 둬요.
- 「첨부」는 메모에 단 파일(사진·증명서·결과물)에서 읽은 글이에요. 거기 있는 사실도 메모 사실처럼 쓰고, 어느 첨부인지는 적지 않아도 돼요.

틀(경험마다)
## 경험 이름
- 기간:
- 소속(회사·학교·기관):
- 내 역할:
### 상황
### 한 일
-
### 결과
### 숫자
- (메모에 있는 숫자와 그 뜻)
### 그 밖

JSON 하나로만 답해 주세요: {{"title": "메모 전체 제목 30자 안", "markdown": "정리한 마크다운"}}

메모
\"\"\"
{memo}
\"\"\"
{attached}"""


class MemoDraftError(ValueError):
    pass


def draft(conn: sqlite3.Connection, memo: str, provider=None, attachments: list[tuple[str, str]] | None = None) -> dict:
    """{"title", "markdown"}. AI 호출 1번(같은 메모면 캐시). attachments: (파일 이름, 읽은 글) — 메모에 단 첨부."""
    memo = (memo or "").strip()
    files = [(n, (t or "").strip()) for n, t in attachments or [] if (t or "").strip()]
    if not memo and not files:
        raise MemoDraftError("정리할 메모를 적거나 글이 있는 첨부를 넣어 주세요.")
    if len(memo) > MAX_CHARS:
        raise MemoDraftError(f"메모가 너무 길어요. {MAX_CHARS:,}자 안으로 나눠서 정리해 주세요.")
    names = known_names(conn)
    clean, _ = mask_text(memo, names)
    room, parts = MAX_CHARS - len(memo), []
    for n, t in files:   # 첨부 글은 남은 자리만큼(메모가 먼저)
        if room <= 200:
            break
        t, _ = mask_text(t[:room], names)
        parts.append(f"첨부 「{mask_text(n, names)[0]}」\n\"\"\"\n{t}\n\"\"\"")
        room -= len(t)
    attached = ("\n" + "\n".join(parts) + "\n") if parts else ""
    provider = provider or client.pick_provider(conn, "memo")
    data = client.complete_json(conn, provider, "memo", VERSION,
                                PROMPT.format(memo=clean or "(메모 글 없음, 첨부만)", unknown=UNKNOWN, attached=attached))
    md = str((data or {}).get("markdown") or "").strip() if isinstance(data, dict) else ""
    if not md:
        raise client.LLMError("AI 답에 정리한 글이 없어요. 잠시 뒤 다시 시도해 주세요.")
    md = re.sub(r"^```(?:markdown|md)?\s*|\s*```$", "", md).strip()
    title = str(data.get("title") or "").strip()[:30]
    return {"title": title, "markdown": md}
