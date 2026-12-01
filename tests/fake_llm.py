"""테스트용 가짜 AI. 프롬프트의 문단을 읽고 낱말 규칙으로 경험을 나눈다."""

import json
import re

from app.services.llm.providers import Reply

RULES = [
    ("동아리", {"title": "투자동아리 기업분석", "role": "밸류에이션 담당", "missing": ["결과를 숫자로 알려 주세요"]}),
    ("아르바이트", {"title": "카페 아르바이트 재고 관리", "action": "발주표를 엑셀로 정리", "missing": ["기간을 알려 주세요"]}),
    ("서포터즈", {"title": "증권사 대학생 서포터즈", "role": "기획"}),
    ("해커톤", {"title": "핀테크 해커톤", "role": "백엔드", "result": "최우수상"}),
    ("부트캠프", {"title": "금융 데이터 부트캠프", "action": "파이썬으로 주가 분석"}),
]
SECTION = {"투자동아리 기업분석": ("동아리", {"동아리명": "투자동아리"}),
           "카페 아르바이트 재고 관리": ("아르바이트", {"근무처": "카페"}),
           "증권사 대학생 서포터즈": ("서포터즈", {"활동명": "증권사 대학생 서포터즈"}),
           "핀테크 해커톤": ("해커톤 참가", {"행사명": "핀테크 해커톤"}),
           "금융 데이터 부트캠프": ("교육 프로젝트", {"프로젝트명": "금융 데이터 부트캠프"})}
# 이야기 없는 칸 줄(학력·자격): 낱말 → (묶음, 칸)
INFO = [
    ("고등학교", ("고등학교", {"학교명": "가나고등학교", "계열": "인문계"})),
    ("투자자산운용사", ("자격증", {"자격증명": "투자자산운용사", "발급기관": "금융투자협회", "취득일": "2024-05"})),
]


class FakeLLM:
    name = "fake"
    model = "fake-1"

    def __init__(self, drop=(), extra=None, rows=True, hide=(), same=()):
        self.prompts: list[str] = []
        self.drop = set(drop)      # 이 낱말이 든 문단은 답에서 빼 본다
        self.extra = extra or {}   # 제목별로 updates 에 넣을 값
        self.rows = rows           # False 면 장부 AI 가 수상 rows 를 빠뜨린 것처럼(점검이 채워야 함)
        self.hide = set(hide)      # 이 낱말이 든 문단은 「이력 아님」으로 잘못 판정해 본다(다시 보기가 찾아야 함)
        self.same = list(same)     # 점검에서 같은 경험이라고 답할 제목 쌍

    def _audit(self, prompt: str) -> dict:
        cards = re.findall(r"^E(\d+) \[([^\]]*)\] (.*)$", prompt, re.M)
        rows = re.findall(r"^R\d+ \[([^\]]+)\] (.*)$", prompt, re.M)
        out = {"rows": [], "same": []}
        for i, sec, line in cards:
            title = line.split(" | ")[0].strip()
            for grade in ("최우수상", "대상", "장려상", "우수상"):
                if grade in line and not any(s == "수상" and title in d for s, d in rows):
                    out["rows"].append({"from": f"E{i}", "section": "수상",
                                        "fields": {"상훈명": f"{title} {grade}", "대회명": title, "수상등급": grade}})
                    break
            if "부트캠프" in line and not any(s == "교육이수" and title in d for s, d in rows):
                out["rows"].append({"from": f"E{i}", "section": "교육이수", "fields": {"과정명": title, "수료여부": "수료"}})
        by_title = {}
        for i, _, line in cards:
            by_title.setdefault(line.split(" | ")[0].strip(), []).append(f"E{i}")
        for a, b in self.same:
            if a in by_title and b in by_title:
                out["same"].append([by_title[a][0], by_title[b][0]])
        return out

    def _recheck(self, prompt: str) -> dict:
        return {"back": [ref for ref, text in re.findall(r"^\[(p\d+)\] \([^)]*\) (.*)$", prompt, re.M)
                         if any(w in text for w, _ in RULES)]}

    def _describe(self, prompt: str) -> dict:
        """줄마다 첫 근거 문단을 첫 채울 칸에 옮긴다."""
        out = {}
        for rid, cols, first in re.findall(r"^R(\d+) \[[^\]]*\].*\n채울 칸: ([^\n]+)\n근거:\n- ([^\n]+)", prompt, re.M):
            out[f"R{rid}"] = {cols.split("·")[0]: first}
        return out

    def available(self):
        return True, None

    def run(self, prompt: str) -> Reply:
        self.prompts.append(prompt)
        if prompt.startswith("너는 취업 준비생의 「장부」를 점검"):
            return Reply(text=json.dumps(self._audit(prompt), ensure_ascii=False), input_tokens=len(prompt) // 2, output_tokens=20)
        if prompt.startswith("아래는 취업 준비생 장부의 줄"):
            return Reply(text=json.dumps(self._describe(prompt), ensure_ascii=False), input_tokens=len(prompt) // 2, output_tokens=20)
        if prompt.startswith("아래는 취업 준비생 자료 중"):
            return Reply(text=json.dumps(self._recheck(prompt), ensure_ascii=False), input_tokens=len(prompt) // 2, output_tokens=20)
        if "「경험」을 정리하는 담당" in prompt[:80]:
            return self._stories(prompt)
        return self._rows(prompt)

    @staticmethod
    def _paras(prompt: str) -> list[tuple[str, str, list[str]]]:
        """(p번호, 글, 문단 옆 [R…])"""
        out = []
        for ref, head, text in re.findall(r"^\[(p\d+)\] \(([^\n]*)\n(.*?)(?=\n\n\[p\d+\]|\Z)", prompt, re.M | re.S):
            m = re.search(r"\[((?:R\d+(?:, )?)+)\]$", head)
            out.append((ref, text, m.group(1).split(", ") if m else []))
        return out

    def _rows(self, prompt: str) -> Reply:
        """첫 번째 읽기(이력서 정리): 문단 → 표준표 줄."""
        hidden = self.hide
        self.hide = set()   # 한 번만 잘못 판정(다시 읽을 땐 제대로)
        rows = re.findall(r"^R(\d+) \[([^\]]+)\] (.*)$", prompt, re.M)
        out = {"paragraphs": [], "new": [], "updates": []}
        made: dict[str, str] = {}

        def row(sec: str, fields: dict) -> str:
            name = next(iter(fields.values()))
            r = next((f"R{i}" for i, s_, d in rows if s_ == sec and name in d), None) or made.get(f"{sec}:{name}")
            if not r:
                r = made[f"{sec}:{name}"] = f"N{len(made) + 1}"
                out["new"].append({"ref": r, "section": sec, "fields": fields})
            return r

        for ref, text, _ in self._paras(prompt):
            if any(w in text for w in self.drop):
                continue
            if any(w in text for w in hidden):
                out["paragraphs"].append({"p": ref, "to": None, "why": "회사 소개"})
                continue
            card = next((c for w, c in RULES if w in text), None)
            if card:
                t = card["title"]
                sec, fields = SECTION[t]
                main = row(sec, fields)
                also = []
                if self.rows and "최우수상" in (card.get("result") or ""):
                    also.append(row("수상", {"상훈명": f"{t} 최우수상", "대회명": t, "수상등급": "최우수상"}))
                out["paragraphs"].append({"p": ref, "to": main, "also": also})
                continue
            info = next((v for w, v in INFO if w in text), None)
            if info:
                out["paragraphs"].append({"p": ref, "to": row(*info)})
                continue
            out["paragraphs"].append({"p": ref, "to": None, "why": "기본 정보"})
        return Reply(text="```json\n" + json.dumps(out, ensure_ascii=False) + "\n```", input_tokens=len(prompt) // 2,
                     output_tokens=50)

    def _stories(self, prompt: str) -> Reply:
        """두 번째 읽기(경험 정리): 문단 → 경험 이야기, 문단 옆 줄을 그 경험에 묶는다."""
        ledger = dict(re.findall(r"^E(\d+) (.+?)(?: \||$| \(줄)", prompt, re.M))
        title_to_e = {t.strip(): f"E{i}" for i, t in ledger.items()}
        out = {"paragraphs": [], "new": [], "updates": []}
        made: dict[str, dict] = {}
        for ref, text, rows in self._paras(prompt):
            if any(w in text for w in self.drop):
                continue
            card = next((c for w, c in RULES if w in text), None)
            if not card:
                out["paragraphs"].append({"p": ref, "to": None})
                continue
            t = card["title"]
            exp = title_to_e.get(t)
            if exp:
                if t in self.extra:
                    out["updates"].append({"to": exp, **self.extra[t], "rows": rows, "conflicts": [
                        dict(c, p=ref) for c in self.extra[t].get("conflicts", [])]})
                elif rows:
                    out["updates"].append({"to": exp, "rows": rows})
            elif t in made:
                exp = made[t]["ref"]
                made[t]["rows"] += [r for r in rows if r not in made[t]["rows"]]
            else:
                exp = f"N{len(made) + 1}"
                made[t] = {"ref": exp, "rows": list(rows), "story": dict(card, tags=["테스트"])}
                out["new"].append(made[t])
            out["paragraphs"].append({"p": ref, "to": exp})
        return Reply(text="```json\n" + json.dumps(out, ensure_ascii=False) + "\n```", input_tokens=len(prompt) // 2,
                     output_tokens=50)
