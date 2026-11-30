

def test_value_derives_degree_and_graduation_type():
    """지원서는 학위·졸업 구분을 먼저 골라야 학교 칸이 켜지는 곳이 많다: 적힌 학교명·졸업일로 알 수 있으면 채운다."""
    from app.services.profile import resume
    items = {"대학교": [{"학교명": "가나대학교", "졸업일": "2020-02", "_source": "ai"}],
             "고등학교": [{"학교명": "가나고등학교", "졸업일": "2099.02", "_source": "ai"}]}
    assert resume.value(items, "r.대학교.1.학위") == "학사"
    assert resume.value(items, "r.대학교.1.졸업구분") == "졸업"
    assert resume.value(items, "r.고등학교.1.졸업구분") == "졸업예정"
    items["대학교"][0]["학교명"] = "가나전문대학"
    assert resume.value(items, "r.대학교.1.학위") == "전문학사"
    items["대학교"][0]["학교명"] = "가나대학"   # 이름만으로는 모른다
    assert resume.value(items, "r.대학교.1.학위") is None
    items["대학교"][0]["학위"] = "석사"
    assert resume.value(items, "r.대학교.1.학위") == "석사"   # 적힌 값이 먼저


def test_entrance_type_name_is_not_a_date():
    from app.services.apply import web
    F = lambda n: type("F", (), {"name": n})()   # noqa: E731
    assert web._name_hint(F("college[0].entranceTypeCode")) is None
    assert web._name_hint(F("highschool.entranceTypeCode")) is None
    assert web._name_hint(F("college[0].entranceDate")) == "admission"
