"""질문 사전의 동의어 확장 + 로컬 글자 검색. 검색은 이력 동일성 판정과 분리한다.

추가 AI/외부 임베딩 없이 후보를 찾고, 일치한 칸에 현재 값의 근거가 없으면 보류한다.
검색 결과를 장부에 쓰거나 자동 입력의 확정 답으로 사용하지 않는다.
"""
import re

from app.services.ledger import evidence
from app.services.profile.resume_catalog import SYNONYMS, norm

STORY_COLUMNS = {"title": "경험명", "period": "기간", "situation": "상황", "role": "역할",
                 "action": "담당업무", "result": "성과", "metrics": "성과", "extra": "보충"}


def concepts(query: str) -> set[str]:
    q = norm(query)
    return {col for col, names in SYNONYMS.items() if any(norm(name) in q for name in (col, *names) if len(norm(name)) >= 2)}


def grams(text: str) -> set[str]:
    words = re.findall(r"[가-힣a-z0-9]+", text.lower())
    return {word[i:i + 2] for word in words for i in range(len(word) - 1)}


def search(conn, query: str, limit: int = 30) -> list[dict]:
    query = query.strip()[:300]
    if len(query) < 2:
        return []
    wanted, tokens = concepts(query), grams(query)
    results = []
    for e in conn.execute("SELECT id,title,period FROM experiences WHERE status!='removed' ORDER BY id"):
        targets = [("experience", e["id"])] + [("item", r[0]) for r in conn.execute(
            "SELECT id FROM resume_items WHERE exp_id=? AND source!='hidden'", (e["id"],))]
        matched, supported, best = set(), [], 0.0
        for kind, target in targets:
            for field, cell in evidence.view(conn, kind, target).items():
                if not cell["value"]:
                    continue
                column = STORY_COLUMNS.get(field, field) if kind == "experience" else field
                overlap = len(tokens & grams(cell["value"])) / max(1, len(tokens))
                score = max(overlap, 1.0 if column in wanted else 0)
                if score < 0.5:
                    continue
                best = max(best, score)
                matched.add(column)
                if cell["status"] != "unverified":
                    supported.append({"kind": kind, "target": target, "field": column})
        if matched:
            results.append({"id": e["id"], "title": e["title"], "period": e["period"] or "",
                            "matched": sorted(matched), "score": best, "sources": supported,
                            "status": "ready" if supported else "hold",
                            "reason": "연결된 근거가 있어요" if supported else "근거 확인이 필요해요"})
    return sorted(results, key=lambda x: (x["status"] != "ready", -x["score"], x["id"]))[:limit]
