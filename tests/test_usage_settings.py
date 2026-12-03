"""F-19 AI 사용량 아끼기, F-21 설정·백업(T-08)."""

import zipfile

import pytest

from app.db.settings import set_setting
from app.services import backup
from app.services.llm import usage
from app.services.llm.client import complete_json
from app.services.llm.providers import LLMError, Reply
from app.services.review import panel
from tests.test_panel_review import PanelLLM, _setup


class One:
    name, model = "fake", "f1"

    def __init__(self):
        self.n = 0

    def available(self):
        return True, None

    def run(self, prompt):
        self.n += 1
        return Reply(text='{"ok": 1}')


def _calls(db, n):
    db.executemany("INSERT INTO llm_calls(purpose, provider, model) VALUES ('x', 'fake', 'f1')", [()] * n)
    db.commit()


def test_month_limit_and_reuse(db):
    set_setting(db, "budget.monthly_calls", 3)
    p = One()
    complete_json(db, p, "t", "v1", "a")
    complete_json(db, p, "t", "v1", "a")          # 같은 입력: 다시 안 부르고 세지도 않음
    assert p.n == 1 and usage.month(db)["calls"] == 1
    set_setting(db, "llm.reuse", False)
    complete_json(db, p, "t", "v1", "a")
    assert p.n == 2
    _calls(db, 1)
    with pytest.raises(LLMError, match="한도"):
        complete_json(db, p, "t", "v1", "b")
    assert p.n == 2
    assert usage.nav_text(db) == "이번 달 AI 3번 / 3번"


def test_panel_blocked_over_80(db):
    pid, qid = _setup(db)
    set_setting(db, "budget.monthly_calls", 200)
    _calls(db, 160)
    two = {"claude": PanelLLM("claude")}
    with pytest.raises(LLMError, match="빠른 검토만"):
        panel.start(db, pid, qid, two)
    set_setting(db, "budget.quick_only_80", False)
    assert panel.start(db, pid, qid, two)["new"]
    pv = panel.preview(db, pid, qid, two)
    assert pv is None or pv["max_calls"] == 31


def test_backup_zip(db, paths):
    (paths.outputs_dir / "지원서").mkdir(parents=True)
    (paths.outputs_dir / "지원서" / "a.docx").write_bytes(b"x")
    out = backup.make(db, paths.data_dir, paths.backups_dir)
    with zipfile.ZipFile(out) as z:
        names = z.namelist()
    assert "app.db" in names and "outputs/지원서/a.docx" in names and not any(n.startswith("backups/") for n in names)
    assert backup.last(paths.backups_dir) is not None


def test_settings_page_and_forms(client):
    page = client.get("/settings").text
    for t in ("비용 아끼기", "공고·관심 직무", "내 데이터", "지금 백업", "평소 검토는 어떤 AI로 할까요?"):
        assert t in page
    db = client.app.state.db
    client.post("/settings/toggle", data={"key": "budget.preview"})          # 끔
    assert usage.setting(db, "budget.preview") is False
    client.post("/settings/toggle", data={"key": "budget.preview", "on": "1"})
    assert usage.setting(db, "budget.preview") is True
    assert client.post("/settings/toggle", data={"key": "materials.folder", "on": "1"}).status_code == 400
    client.post("/settings/budget", data={"monthly_calls": "500", "max_tokens": "6000"})
    assert usage.setting(db, "budget.monthly_calls") == 500 and usage.max_prompt_chars(db) == 9000
    client.post("/settings/chip", data={"group": "jobs", "value": "WM"})
    assert "WM" in db.execute("SELECT value_json FROM settings WHERE key = 'collect.jobs'").fetchone()[0]
    assert "채용 사이트 · RSS" not in page                                    # 하지 않는 자동 수집 설정은 없앰
    assert "chrome://extensions" in page                                     # 공고 찾는 창 대신 크롬 확장
    client.post("/settings/review-ai", data={"provider": "gemini"})
    assert '"gemini"' in db.execute("SELECT value_json FROM settings WHERE key = 'llm.review'").fetchone()[0]
    assert "백업했어요" in client.post("/settings/backup").text
    assert "이번 달 AI 0번 / 500번" in client.get("/settings").text


def test_pick_folder_in_app(client, tmp_path, monkeypatch):
    """폴더 고르기는 앱 화면 안에서: 바로 가기 → 폴더 눌러 들어가기 → 「이 폴더로」."""
    home = tmp_path / "home"
    (home / "Desktop" / "취준" / "경험").mkdir(parents=True)
    (home / "Desktop" / "취준" / "이력서.md").write_text("x", encoding="utf-8")
    (home / "Desktop" / ".숨김").mkdir()
    (home / "Documents").mkdir()
    monkeypatch.setenv("USERPROFILE", str(home))
    page = client.get("/materials").text
    assert 'href="/materials/browse"' in page and "폴더 고르기" in page
    r = client.get("/materials/browse")
    assert "바탕화면" in r.text and "문서" in r.text and "취준" in r.text and ".숨김" not in r.text
    r = client.get("/materials/browse", params={"path": str(home / "Desktop" / "취준")})
    assert "경험" in r.text and "파일 1개" in r.text and "이 폴더로" in r.text
    assert client.post("/materials/pick", follow_redirects=False).headers["location"] == "/materials/browse"
    client.post("/materials/folder", data={"folder": str(home / "Desktop" / "취준")})
    from app.db.settings import get_setting
    assert get_setting(client.app.state.db, "materials.folder") == str((home / "Desktop" / "취준").resolve())
    # 없는 경로를 주면 내 폴더에서 시작
    assert "바탕화면" in client.get("/materials/browse", params={"path": str(tmp_path / "없음")}).text


def test_css_has_version(client):
    import re
    assert re.search(r'app\.css\?v=[0-9a-f]{10}"', client.get("/settings").text)
