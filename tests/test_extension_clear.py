"""패널을 닫으면 지원서 화면의 파랑·주황 테두리와 말풍선이 지워지는지.

진짜 Chrome 옆 패널은 테스트에서 열고 닫을 수 없어서, background.js 를 가짜 chrome 위에서 돌린다.
옛날엔 ① 백그라운드가 잠들면(30초) 패널과의 끈과 「어느 탭」 기억이 같이 사라져 패널을 닫아도 아무도 안 지웠고
② 확장을 다시 불러오면(↻) 새 content.js 는 옛 코드가 그린 테두리를 몰라 못 지웠다."""
from __future__ import annotations

from pathlib import Path

from tests.test_apply import page  # noqa: F401  (page 는 fixture)

EXT = Path(__file__).resolve().parents[1] / "app" / "extension"

FAKE_CHROME = """
(src) => {
  const store = window.__store || (window.__store = {});
  const ev = () => { const fs = []; return { addListener: (f) => fs.push(f), fire: (...a) => fs.forEach((f) => f(...a)), fs }; };
  const cleared = window.__cleared || (window.__cleared = []);
  const chrome = {
    sidePanel: { setPanelBehavior: async () => {}, onClosed: ev() },
    storage: { session: { get: async (k) => ({ [k]: store[k] }), set: async (o) => Object.assign(store, JSON.parse(JSON.stringify(o))) } },
    scripting: { executeScript: async ({ target, func }) => { cleared.push(target.tabId); func(); return []; } },
    runtime: { onConnect: ev() },
  };
  new Function("chrome", src)(chrome);   // 서비스 워커가 (다시) 깨어나 background.js 를 처음부터 돈다
  window.__bg = chrome;
  return true;
}
"""


def _boot(page):
    page.evaluate(FAKE_CHROME, (EXT / "background.js").read_text(encoding="utf-8"))


def _port(page):
    """패널이 끈을 잇는다. 돌려준 이름으로 메시지를 보내거나 끊는다."""
    page.evaluate("""() => {
      const msg = [], dis = [];
      const port = { name: "sjh-panel", onMessage: { addListener: (f) => msg.push(f) }, onDisconnect: { addListener: (f) => dis.push(f) } };
      window.__bg.runtime.onConnect.fire(port);
      window.__port = { send: (m) => msg.forEach((f) => f(m)), close: () => dis.forEach((f) => f()) };
    }""")


def _marked(page, html='<input id="a" style="outline: 1px dotted green"><input id="b">'):
    page.set_content(html)
    page.add_script_tag(path=str(EXT / "content.js"))
    fs = page.evaluate("() => window.__sjh.scan('f')")
    page.evaluate("(l) => window.__sjh.mark(l)", [[fs[0]["sjh"], "app"], [fs[1]["sjh"], "me"]])
    page.evaluate("(s) => window.__sjh.point(s, '여기 적어 주세요', 1)", fs[1]["sjh"])
    assert page.evaluate("() => document.querySelectorAll('[data-sjh-mark]').length") == 2


def _clean(page) -> bool:
    return page.evaluate("""() => !document.querySelector('[data-sjh-mark],[data-sjh-layer]')
      && document.getElementById('a').style.outline.includes('dotted') && !document.getElementById('b').style.outline""")


def test_closing_the_panel_after_the_background_slept_clears_marks(page):
    _marked(page)
    _boot(page)
    _port(page)
    page.evaluate("() => window.__port.send({ tabId: 7, windowId: 1 })")
    page.wait_for_timeout(50)
    _boot(page)   # 30초 조용해 잠들었다 다시 깸: 변수는 사라지고 storage.session 만 남는다
    page.evaluate("() => window.__bg.sidePanel.onClosed.fire({ windowId: 1 })")   # 패널 닫힘
    page.wait_for_timeout(50)
    assert page.evaluate("() => window.__cleared") == [7]
    assert _clean(page)


def test_disconnect_clears_and_switching_tabs_clears_the_old_tab(page):
    _marked(page)
    _boot(page)
    _port(page)
    page.evaluate("() => window.__port.send({ tabId: 7, windowId: 1 })")
    page.wait_for_timeout(50)
    page.evaluate("() => window.__port.send({ tabId: 8, windowId: 1 })")   # 다른 탭으로
    page.wait_for_timeout(50)
    assert page.evaluate("() => window.__cleared") == [7]
    page.evaluate("() => window.__port.close()")   # 패널 닫힘(끈 끊김)
    page.wait_for_timeout(50)
    assert page.evaluate("() => window.__cleared") == [7, 8]
    assert _clean(page)


def test_marks_from_an_old_extension_copy_are_cleared(page):
    """확장을 ↻ 로 다시 불러오면 새 content.js 는 옛 코드의 기억이 없다. 화면에 남은 표시만 보고 지운다."""
    _marked(page)
    page.evaluate("() => { delete window.__sjh; }")   # 옛 코드는 사라졌다
    page.add_script_tag(path=str(EXT / "content.js"))
    page.evaluate("() => window.__sjh.clear()")
    assert _clean(page)
