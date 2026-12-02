"""메모 MD 에디터와 「경험 초안으로 정리」(F-26)."""

import json

from app.services.llm import client as llm_client
from app.services.llm.providers import Reply


class FakeMemoLLM:
    name = "claude"
    model = "fake"

    def __init__(self):
        self.prompts = []

    def available(self):
        return True, ""

    def run(self, prompt):
        self.prompts.append(prompt)
        md = "## 교내 해커톤\n- 기간: 2024-05\n- 소속(회사·학교·기관): ［모름］\n### 한 일\n- **화면** 담당\n### 숫자\n- 3등"
        return Reply(text=json.dumps({"title": "교내 해커톤", "markdown": md}, ensure_ascii=False))


def test_memo_saved_as_md_and_kept_on_error(client, tmp_path):
    folder = tmp_path / "취업"
    folder.mkdir()
    client.post("/materials/folder", data={"folder": str(folder)})
    r = client.post("/materials/memo", data={"title": "", "body": "# 동아리 회계\n- 장부 3개를 합침"}, follow_redirects=True)
    files = list((folder / "메모").glob("*.md"))
    assert len(files) == 1 and "동아리 회계" in files[0].name
    assert "메모를 폴더에 저장하고 읽었어요" in r.text


def test_draft_fills_editor_without_saving(client, tmp_path, monkeypatch):
    fake = FakeMemoLLM()
    monkeypatch.setattr(llm_client, "pick_provider", lambda conn, purpose: fake)
    folder = tmp_path / "취업"
    folder.mkdir()
    client.post("/materials/folder", data={"folder": str(folder)})
    memo = "작년 5월 해커톤 나갔음 화면 맡았고 3등 함. 내 번호 010-1234-5678"
    r = client.post("/materials/memo/draft", data={"title": "", "body": memo})
    assert "경험 초안으로 정리했어요" in r.text
    assert "## 교내 해커톤" in r.text and "［모름］" in r.text
    assert "data-md-undo" in r.text and "작년 5월 해커톤" in r.text      # 정리 전 메모로 되돌릴 수 있다
    assert "010-1234-5678" not in fake.prompts[0]                        # 연락처는 가려서 보낸다
    assert not (folder / "메모").exists()                                # 저장은 동생이 누를 때만
    # 같은 메모면 AI 를 다시 부르지 않는다
    client.post("/materials/memo/draft", data={"title": "", "body": memo})
    assert len(fake.prompts) == 1


def test_draft_without_ai_keeps_memo(client, tmp_path):
    folder = tmp_path / "취업"
    folder.mkdir()
    client.post("/materials/folder", data={"folder": str(folder)})
    r = client.post("/materials/memo/draft", data={"title": "제목", "body": "마구 적은 메모"})
    assert "마구 적은 메모" in r.text and "toast" in r.text


def test_preview_renders_headings(client):
    r = client.post("/materials/memo/preview", data={"body": "## 한 일\n- **화면**\n---\n<script>x</script>"})
    assert 'md-h2' in r.text and "<strong>화면</strong>" in r.text and "<hr>" in r.text
    assert "<script>" not in r.text
