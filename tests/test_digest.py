"""경험 상세 「한눈에」. 가짜 AI·가짜 카드만 쓴다."""

import json

from app.services.ledger import digest


class FakeDigestLLM:
    name = "claude"
    model = "fake"

    def __init__(self):
        self.prompts = []

    def available(self):
        return True, None

    def run(self, prompt):
        from app.services.llm.providers import Reply
        self.prompts.append(prompt)
        ids = [line[2:-1] for line in prompt.splitlines() if line.startswith("[E")]
        return Reply(text=json.dumps({f"E{i}": {
            "one_line": "문서 검사 모듈 개발", "situation": ["검사가 느렸음", "검사가 느렸음"],
            "role": ["백엔드 담당"], "action": ["병렬 호출로 바꿈"], "result": ["검사 시간 단축"],
            "numbers": [{"label": "검사 시간", "before": "17초", "after": "7.5초"}, {"label": "x"}],
            "skills": ["파이썬"]} for i in ids}, ensure_ascii=False), input_tokens=1, output_tokens=1)


def _exp(db, title="문서 검사 모듈", **kw):
    cols = {"title": title, "card_text": title, "situation": "검사가 느렸다.\n검사가 느렸다", "action": "병렬로 바꿈",
            "metrics": "17초 → 7.5초"} | kw
    db.execute(f"INSERT INTO experiences({','.join(cols)}) VALUES ({','.join('?' * len(cols))})", list(cols.values()))
    db.commit()
    return db.execute("SELECT max(id) FROM experiences").fetchone()[0]


def test_make_only_changed_cards(db):
    a, b = _exp(db), _exp(db, "카페 아르바이트")
    llm = FakeDigestLLM()
    assert digest.make(db, provider=llm) == 2 and len(llm.prompts) == 1
    d = digest.get(db, a)
    assert d["data"]["situation"] == ["검사가 느렸음"] and d["data"]["numbers"] == [
        {"label": "검사 시간", "before": "17초", "after": "7.5초"}] and not d["stale"]
    assert digest.make(db, provider=llm) == 0
    db.execute("UPDATE experiences SET result = '보고서 3건' WHERE id = ?", (b,))
    db.commit()
    assert digest.get(db, b)["stale"] and digest.stale_ids(db) == [b]
    assert digest.make(db, provider=llm) == 1 and f"[E{a}]" not in llm.prompts[-1]


def test_fallback_lines_and_numbers():
    assert digest.lines("검사가 느렸다.\n검사가 느렸다\n결과 좋음") == ["검사가 느렸다", "결과 좋음"]
    assert digest.number_bits("시간 17초 → 7.5초, 성공률 99%") == ["17초 → 7.5초", "99%"]
    assert digest.compare("17초", "7.5초")["change"] == -56 and digest.compare("3명", "5%") is None


def test_detail_page(client, monkeypatch):
    db = client.app.state.db
    eid = _exp(db)
    r = client.get(f"/experiences/{eid}")
    assert "AI로 한눈에 정리" in r.text and "검사가 느렸다" in r.text and "17초 → 7.5초" in r.text
    assert r.text.count("<li>검사가 느렸다</li>") == 1        # 겹친 줄은 하나만
    monkeypatch.setattr(digest, "pick_provider", lambda conn, purpose: FakeDigestLLM())
    r = client.post(f"/experiences/{eid}/digest", follow_redirects=True)
    assert "문서 검사 모듈 개발" in r.text and "-56%" in r.text and "병렬 호출로 바꿈" in r.text
    assert "AI로 한눈에 정리" not in r.text
    r = client.get("/experiences")
    assert "AI로 모두 정리" not in r.text
