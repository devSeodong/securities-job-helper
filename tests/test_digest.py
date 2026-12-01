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
    assert [b["value"] for b in digest.number_bits("시간 17초 → 7.5초, 성공률 99%")] == ["17초 → 7.5초", "99%"]
    bits = digest.number_bits("검색 응답 시간 17초 → 7.5초로 단축; 슬라이드 253개 처리")
    assert [b["label"] for b in bits] == ["검색 응답 시간 … 단축", "슬라이드 … 처리"]
    assert digest.compare("17초", "7.5초")["change"] == -56 and digest.compare("3명", "5%") is None


def test_detail_page(client, monkeypatch):
    db = client.app.state.db
    eid = _exp(db)
    r = client.get(f"/experiences/{eid}")
    assert "장부를 정리할 때 같이 만들어요" in r.text and "검사가 느렸다" in r.text and "17초 → 7.5초" in r.text
    assert r.text.count("<li>검사가 느렸다</li>") == 1        # 겹친 줄은 하나만
    monkeypatch.setattr(digest, "pick_provider", lambda conn, purpose: FakeDigestLLM())
    r = client.post(f"/experiences/{eid}/digest", follow_redirects=True)
    assert "문서 검사 모듈 개발" in r.text and "-56%" in r.text and "병렬 호출로 바꿈" in r.text
    assert "장부를 정리할 때 같이 만들어요" not in r.text
    r = client.get("/experiences")
    assert "한눈에 요약 만들기" not in r.text


def test_list_row_is_short():
    # 장부 표 한 줄엔 숫자 조각 두 개와 한 줄 요약만(긴 글은 상세에)
    from app.routes.experiences import metric_bits
    assert metric_bits("피어 12개사 · 보고서 40쪽") == ["피어 12개사", "보고서 40쪽"]
    long = "처리 시간 약 17초 → 7.5초(배치 호출 전환); 청크 253개(50자 미만 218개) → 44개; 포맷 7개 지원"
    assert metric_bits(long) == ["처리 시간 약 17초 → 7.5초", "청크 253개 → 44개", "포맷 7개 지원"]
    assert metric_bits("결과 좋음") == [] and metric_bits(None) == []


def test_list_uses_digest_and_hides_long_text(client, monkeypatch):
    db = client.app.state.db
    eid = _exp(db)
    long_role = "기획, 설계, 풀스택 및 AI 개발 주도 " * 10
    db.execute("UPDATE experiences SET role = ?, metrics = ? WHERE id = ?",
               (long_role, "검사 17초 → 7.5초; 청크 253개 → 44개; 포맷 7개; 기간 19일", eid))
    db.commit()
    r = client.get("/experiences")
    assert long_role.strip() not in r.text and "…" in r.text and "외 2개" in r.text
    monkeypatch.setattr(digest, "pick_provider", lambda conn, purpose: FakeDigestLLM())
    client.post(f"/experiences/{eid}/digest")
    r = client.get("/experiences")
    assert "문서 검사 모듈 개발" in r.text            # AI 한 줄 요약이 있으면 그걸 쓴다


def test_period_lines():
    from app.routes.pages import period_lines
    assert period_lines("인턴 2026.07 ~ 2026.10, 정규직 2026.10 ~ 재직 중") == ["인턴 2026.07 ~ 2026.10", "정규직 2026.10 ~ 재직 중"]
    assert period_lines("2024/03 ~ 2025/02") == ["2024/03 ~ 2025/02"] and period_lines(None) == []
    from app.routes.pages import period_split
    assert period_split("정규직 2026.10 ~ 재직 중") == ("정규직", "2026.10 ~ 재직 중")
    assert period_split("2025.07 ~ 2025.08") == ("", "2025.07 ~ 2025.08")
