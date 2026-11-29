"""되돌릴 수 없는 버튼은 브라우저 기본 창이 아니라 앱 안 모달로 묻는다."""

from pathlib import Path

from tests.test_apply import page  # noqa: F401  같은 브라우저 준비

JS = Path(__file__).resolve().parents[1] / "app" / "static" / "app.js"


def test_confirm_uses_in_app_modal(page):
    dialogs = []
    page.on("dialog", lambda d: (dialogs.append(d.message), d.dismiss()))
    page.set_content('<form method="post" action="about:blank" data-nobusy data-confirm-ok="지우기" '
                     'data-confirm="이 공고를 지울까요?" onsubmit="window.sent=(window.sent||0)+1;return false">'
                     '<button type="submit">지우기</button></form>')
    page.add_script_tag(path=str(JS))
    page.click("form button")
    dlg = page.locator("#sjh-confirm")
    assert dlg.evaluate("d => d.open") and "이 공고를 지울까요?" in dlg.inner_text()
    page.click('#sjh-confirm [value="no"]')
    assert page.evaluate("window.sent || 0") == 0
    page.click("form button")
    assert page.locator('#sjh-confirm [value="yes"]').inner_text() == "지우기"
    page.click('#sjh-confirm [value="yes"]')
    assert page.evaluate("window.sent || 0") == 1
    assert dialogs == []    # 브라우저 기본 알림창은 한 번도 안 뜬다
