from app.services.apply import web
from tests.test_apply import page, _open  # noqa: F401


def test_invalid_nonempty_field_is_not_treated_as_done(db):
    fields = web.fields_from([{"sjh": "one", "label": "입학일", "value": "2025.99", "issue": "invalid"}])
    row, = web.plan(db, 1, fields, use_ai=False)
    assert row["status"] == "ask" and "형식" in row["why"]


def test_scan_reports_validation_without_reading_hidden_codes(page, tmp_path):
    raw = _open(page, tmp_path, '''<label>입학일<input name="date" value="2025.99" pattern="[0-9]{4}-[0-9]{2}"></label>
      <div><label>학교명<input name="schoolName" value="가상대학교" placeholder="학교 검색"></label>
      <input type="hidden" name="schoolCode" value=""></div>
      <label>비밀번호<input type="password" value="do-not-read" aria-invalid="true"></label>''')
    date = next(f for f in raw if f["name"] == "date")
    school = next(f for f in raw if f["name"] == "schoolName")
    assert date["issue"] == "invalid"
    assert school["issue"] == "unselected"
    assert "schoolCode" not in str(raw) and "do-not-read" not in str(raw)
    page.locator('[name="schoolCode"]').evaluate('(el) => el.value = "private-site-code"')
    again = page.evaluate('() => __sjh.scan("f")')
    assert not next(f for f in again if f["name"] == "schoolName")["issue"]
    assert "private-site-code" not in str(again)


def test_late_validation_error_changes_fill_result(page, tmp_path):
    raw = _open(page, tmp_path, '''<label>담당업무<input id="work"></label><script>
      document.querySelector('input').addEventListener('change', e => setTimeout(() => e.target.setAttribute('aria-invalid','true'), 100));
      </script>''')
    result = page.evaluate('(sjh) => __sjh.fillSteps([{sjh, value:"공시 분석"}], false, {})', raw[0]["sjh"])
    assert result[raw[0]["sjh"]] == "invalid"


def test_date_methods_are_scoped_and_invalidated_without_storing_values(page, tmp_path):
    raw = _open(page, tmp_path, '<label>입학일<input name="schoolStart"></label><label>취득일<input name="licenseDate"></label>')
    page.evaluate('(items) => __sjh.fillSteps(items,false,{})', [
        {"sjh": raw[0]["sjh"], "value": "2025-01"}, {"sjh": raw[1]["sjh"], "value": "2024.02"}])
    tips = page.evaluate('() => __sjh.tips()')
    assert len(tips) == 2 and set(tips.values()) == {"dash", "dot"}
    assert all(key.startswith("date:") for key in tips)
    assert "2025" not in str(tips) and "2024" not in str(tips)
    page.locator('[name="schoolStart"]').evaluate('(el) => el.setAttribute("aria-invalid", "true")')
    later = page.evaluate('() => __sjh.tips()')
    assert list(later.values()).count(None) == 1
