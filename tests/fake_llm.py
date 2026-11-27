"""테스트용 가짜 AI. 프롬프트의 문단을 읽고 낱말 규칙으로 경험을 나눈다."""

import json
import re

from app.services.llm.providers import Reply

RULES = [
    ("동아리", {"title": "투자동아리 기업분석", "role": "밸류에이션 담당", "missing": ["결과를 숫자로 알려 주세요"]}),
    ("아르바이트", {"title": "카페 아르바이트 재고 관리", "action": "발주표를 엑셀로 정리", "missing": ["기간을 알려 주세요"]}),
    ("서포터즈", {"title": "증권사 대학생 서포터즈", "role": "기획"}),
]


class FakeLLM:
    name = "fake"
    model = "fake-1"

    def __init__(self, drop=(), extra=None):
        self.prompts: list[str] = []
        self.drop = set(drop)      # 이 낱말이 든 문단은 답에서 빼 본다
        self.extra = extra or {}   # 제목별로 updates 에 넣을 값

    def available(self):
        return True, None

    def run(self, prompt: str) -> Reply:
        self.prompts.append(prompt)
        ledger = dict(re.findall(r"^E(\d+) \| ([^|\n]+)", prompt, re.M))
        title_to_e = {t.strip(): f"E{i}" for i, t in ledger.items()}
        paras = re.findall(r"^\[(p\d+)\] \([^)]*\)[^\n]*\n(.*?)(?=\n\n\[p\d+\]|\Z)", prompt, re.M | re.S)
        out = {"paragraphs": [], "new": [], "updates": []}
        made: dict[str, str] = {}
        for ref, text in paras:
            if any(w in text for w in self.drop):
                continue
            for word, card in RULES:
                if word in text:
                    t = card["title"]
                    exp = title_to_e.get(t) or made.get(t)
                    if not exp:
                        exp = f"N{len(made) + 1}"
                        made[t] = exp
                        out["new"].append(dict(card, ref=exp, tags=["테스트"]))
                    elif t in self.extra:
                        out["updates"].append({"exp": exp, **self.extra[t], "conflicts": [
                            dict(c, p=ref) for c in self.extra[t].get("conflicts", [])]})
                    out["paragraphs"].append({"p": ref, "exp": exp, "why": ""})
                    break
            else:
                out["paragraphs"].append({"p": ref, "exp": None, "why": "기본 정보"})
        return Reply(text="```json\n" + json.dumps(out, ensure_ascii=False) + "\n```", input_tokens=len(prompt) // 2,
                     output_tokens=50)
