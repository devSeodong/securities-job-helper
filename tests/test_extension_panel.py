"""실제 패널 파일을 로컬 Chromium에서 열고 Chrome API만 대체한다."""
from pathlib import Path

from tests.test_apply import page  # noqa: F401


PANEL = Path(__file__).resolve().parents[1] / "app" / "extension" / "panel.html"


def open_panel(page):
    page.route("http://**/*", lambda route: route.abort())
    page.add_init_script("""
      const eventStub = {addListener() {}};
      window.chrome = {
        storage: {local: {get: async () => ({})}},
        tabs: {query: async () => [], onActivated: eventStub, onUpdated: eventStub},
        runtime: {onMessage: eventStub}
      };
    """)
    page.goto(PANEL.as_uri())


def test_panel_waits_for_confirmation_and_discards_on_reset(page):
    open_panel(page)
    page.evaluate("""() => {
      window.sent = [];
      api = async (path, edit) => {sent.push(edit); return {key: edit.key};};
      st.rows = [{sjh: "f1", key: "r.인턴경력.1.부서", label: "부서", target: "original"}];
      remember("f1", "이전");
      remember("f1", "기획");
    }""")
    assert page.evaluate("sent.length") == 0
    assert page.locator("#suggestions > div").count() == 1
    page.get_by_text("장부에 반영", exact=True).click()
    edit, = page.evaluate("sent")
    assert edit["confirmed"] and edit["value"] == "기획" and edit["target"] == "original"
    page.evaluate('remember("f1", "다른 값"); reset()')
    assert page.locator("#suggestions > div").count() == 0
    assert page.evaluate("sent.length") == 1


def test_exhausted_retries_leave_visible_required_field(page):
    open_panel(page)
    page.evaluate("""async () => {
      scan_plan = async () => ({});
      mark = async () => {};
      run = async () => {};
      st.rows = [{sjh: "f1", label: "학교명", status: "ready", required: true}];
      st.round = 2;
      await finish(false);
    }""")
    assert "필수 1개" in page.locator("#msg").inner_text()
    assert page.locator("#n-me").inner_text() == "1"
    assert page.locator("#n-app").inner_text() == "0"
