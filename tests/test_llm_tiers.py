"""쉬운 일은 가벼운 모델, 판단이 필요한 일은 기본 모델. 가벼운 모델이 답하지 못하면 기본 모델로 한 번 더."""

from app.db.settings import set_setting
from app.services.llm import client
from app.services.llm.providers import LLMError, Reply


class Cli:
    name = "claude"
    calls: list = []
    broken: set = set()

    def __init__(self, model=""):
        self.model = model or "default"
        self._model_flag = model

    def available(self):
        return True, None

    def run(self, prompt):
        Cli.calls.append(self.model)
        if self.model in Cli.broken:
            raise LLMError("그런 모델은 없어요")
        return Reply(text='{"ok": true}')


def _setup(monkeypatch):
    monkeypatch.setitem(client.PROVIDERS, "claude", Cli)
    Cli.calls, Cli.broken = [], set()
    return client.real_pick_provider


def test_easy_work_uses_light_model_and_hard_work_default(db, monkeypatch):
    pick = _setup(monkeypatch)
    assert pick(db, "forms").model == "haiku" and pick(db, "digest").model == "haiku" and pick(db, "posting").model == "haiku"
    for purpose in ("ledger", "essay", "review", "gaps"):
        assert pick(db, purpose).model == "default"

    set_setting(db, "llm.light", False)   # 설정 「쉬운 일은 가벼운 AI로」 끄기
    assert pick(db, "forms").model == "default"


def test_light_model_failure_falls_back_to_default(db, monkeypatch):
    pick = _setup(monkeypatch)
    Cli.broken = {"haiku"}
    assert client.complete_json(db, pick(db, "forms"), "form_map", "v1", "칸 이름") == {"ok": True}
    assert Cli.calls == ["haiku", "default"]
    models = [r[0] for r in db.execute("SELECT model FROM llm_calls")]
    assert models == ["default"]


def test_settings_has_light_toggle(client):
    assert "쉬운 일은 가벼운 AI로" in client.get("/settings").text
    client.post("/settings/toggle", data={"key": "llm.light", "on": ""})
    from app.services.llm.client import light_on
    assert light_on(client.app.state.db) is False


def test_tests_never_reach_a_real_cli():
    """이름을 가져간 모듈(`from client import pick_provider`)까지 테스트에선 진짜 CLI 를 고르지 못한다."""
    import sys
    from app.services.forms import mapping  # noqa: F401  이름을 가져가는 모듈
    for name, mod in list(sys.modules.items()):
        if name.startswith("app."):
            assert getattr(mod, "pick_provider", None) is not client.real_pick_provider, name
            assert getattr(mod, "web_provider", None) is not client.real_web_provider, name
