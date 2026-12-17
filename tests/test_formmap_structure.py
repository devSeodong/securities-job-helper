from app.services.apply import formmap, web


def frame(title, button="추가"):
    fields = web.fields_from([{"sjh": "f1", "label": "학교명", "tag": "input", "type": "text"}])
    outline = [{"boxes": [{"id": "top", "parent": None}], "items": [
        {"t": "x", "text": title, "box": "top"}, {"t": "f", "sjh": "f1", "box": "top"},
        {"t": "b", "id": "btn", "text": button, "box": "top"}]}]
    return outline, fields


def test_heading_changes_mapping_cache_key(db):
    first = formmap.prepare(db, *frame("고등학교"))
    second = formmap.prepare(db, *frame("대학원"))
    assert first.shape != second.shape


def test_typed_values_do_not_change_structure_or_enter_prompt(db):
    outline, fields = frame("고등학교")
    first = formmap.prepare(db, outline, fields)
    fields[0].value = "가상의 개인 학교명"
    second = formmap.prepare(db, outline, fields)
    assert first.shape == second.shape
    assert fields[0].value not in second.text


def test_ai_cannot_mark_next_as_an_add_button(db):
    prep = formmap.prepare(db, *frame("학력", "다음 단계"))
    result = formmap.interpret(db, prep, {"groups": [{"box": "G1", "ledger": ["대학교"],
        "repeat": "add_button", "button": "B1"}], "never": []})
    assert result.groups[0].repeat == "none"
    assert result.groups[0].button is None


def test_repeat_fields_follow_screen_order(db):
    outline, fields = frame("자격증")
    fields += web.fields_from([{"sjh": "f2", "label": "취득일", "tag": "input"}])
    outline[0]["items"].insert(2, {"t": "f", "sjh": "f2", "box": "top"})
    prep = formmap.prepare(db, outline, fields)
    result = formmap.interpret(db, prep, {"groups": [{"box": "G1", "ledger": ["자격증"],
        "repeat": "add_button", "button": "B1"}]})
    assert result.groups[0].fields == ["f1", "f2"]
