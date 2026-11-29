"""자격증·어학 AI 정리. 가짜 AI·가짜 자료만 쓴다."""

import json

from app.services.profile import credentials


class FakeCredLLM:
    name = "claude"
    model = "fake"

    def __init__(self):
        self.prompts = []

    def available(self):
        return True, None

    def run(self, prompt):
        from app.services.llm.providers import Reply
        self.prompts.append(prompt)
        return Reply(text=json.dumps({
            "certs": [{"name": "정보처리기사", "issuer": "한국산업인력공단", "date": "2024-09"},
                      {"name": "정보처리기사", "issuer": "", "date": ""}, {"name": ""}],
            "langs": [{"test": "OPIc", "score": "IH", "date": ""}]}, ensure_ascii=False), input_tokens=1, output_tokens=1)


def _setup(client, tmp_path):
    folder = tmp_path / "f"
    folder.mkdir()
    (folder / "이력서.txt").write_text(
        "면허사항 자격명칭 주관처 정보처리기사 한국산업인력공단 2024.09.10\n\n어학 OPIc IH\n\n카페에서 일했어요.",
        encoding="utf-8")
    client.post("/materials/folder", data={"folder": str(folder)})
    return client.app.state.db


def test_refresh_once_and_view(client, tmp_path, monkeypatch):
    db = _setup(client, tmp_path)
    llm = FakeCredLLM()
    from app.services.profile.store import profile_view
    v = profile_view(db)
    assert v["cred_pending"] and not [f for f in v["fields"] if f["key"] in ("cert", "lang")]   # 규칙 값은 안 보여 줌
    assert credentials.is_stale(db)
    r = credentials.refresh(db, llm)
    assert r["certs"] == [{"name": "정보처리기사", "issuer": "한국산업인력공단", "date": "2024-09"}]
    assert "카페에서" not in llm.prompts[0]                     # 자격·어학 문단만 보낸다
    assert not credentials.is_stale(db) and credentials.refresh(db, llm) and len(llm.prompts) == 1
    from app.services.profile.store import profile_view
    v = profile_view(db)
    assert not [f for f in v["fields"] if f["key"] in ("cert", "lang")]
    assert v["creds"]["certs"] == [{"name": "정보처리기사", "issuer": "한국산업인력공단", "date": "2024.09", "mine": False}]
    assert v["creds"]["langs"] == [{"test": "OPIc", "score": "IH", "date": "", "mine": False}]


def test_question_skipped_when_known_and_answer_saved(client, tmp_path):
    from app.services.questions import experience as q
    db = _setup(client, tmp_path)
    credentials.refresh(db, FakeCredLLM())
    db.execute("INSERT INTO experiences(title, missing_json) VALUES ('자격증·어학 취득', ?)",
               (json.dumps(["OPIc 등급을 알려 주세요", "TOEIC 점수를 알려 주세요"], ensure_ascii=False),))
    db.commit()
    q.sync(db)
    texts = [r[0] for r in db.execute("SELECT text FROM questions WHERE status = 'open'")]
    assert texts == ["TOEIC 점수를 알려 주세요"]                 # OPIc 는 자료에 있어서 안 묻는다
    row = db.execute("SELECT extra, missing_json FROM experiences").fetchone()
    assert "OPIc IH" in row[0] and "OPIc" not in row[1]
    qid = db.execute("SELECT id FROM questions WHERE status = 'open'").fetchone()[0]
    q.answer(db, qid, "850점이에요")
    langs = [x for x in credentials.all_items(db)["langs"]]
    assert {"test": "TOEIC", "score": "850", "date": "", "user": True} in langs


def test_old_answers_are_imported(client, tmp_path):
    db = _setup(client, tmp_path)
    db.execute("INSERT INTO questions(origin, origin_id, text, missing, status, answer, created_at) "
               "VALUES ('experience', 1, 'q', 'TOEIC Speaking 등급을 알려 주세요', 'answered', 'IM3 받았어요', '2026-11-29')")
    db.commit()
    credentials.refresh(db, FakeCredLLM())
    assert {"test": "TOEIC Speaking", "score": "IM3", "date": "", "user": True} in credentials.all_items(db)["langs"]


def test_button(client, tmp_path, monkeypatch):
    _setup(client, tmp_path)
    assert "AI로 자격·어학 정리" in client.get("/materials").text
    monkeypatch.setattr(credentials, "pick_provider", lambda conn, purpose: FakeCredLLM())
    r = client.post("/profile/credentials", follow_redirects=True)
    assert "자격증 1개, 어학 1개로 정리했어요" in r.text and "AI로 자격·어학 정리" not in r.text
    assert 'class="certs"' in r.text and "<strong>IH</strong>" in r.text
