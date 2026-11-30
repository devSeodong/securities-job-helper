"""목록이 긴 화면엔 찾기 칸이 있고, 줄마다 찾을 글이 붙는다(거르기는 app.js data-find)."""

from app.services.ledger import items as ledger_items
from tests.fixtures import make_docx
from tests.test_questions import add_exp

FIND = 'type="search" data-find='


def test_finder_script_is_shared(client):
    js = client.get("/static/app.js").text
    assert "input[data-find]" in js and "is-nofind" in js and "Escape" in js


def test_experiences_and_questions_search(client):
    db = client.app.state.db
    for i in range(9):
        add_exp(db, title=f"가짜 동아리 활동 {i}")
    r = client.get("/experiences").text
    assert FIND + '"#cards"' in r and "sjh:refilter" in r       # 분류 탭을 바꿔도 찾기가 다시 걸림
    q = client.get("/questions").text
    assert FIND + '"#qcards"' in q


def test_short_lists_have_no_search(client):
    db = client.app.state.db
    add_exp(db, title="가짜 경험 하나")
    assert FIND not in client.get("/experiences").text
    assert FIND not in client.get("/questions").text
    assert FIND not in client.get("/resume").text


def test_resume_search_covers_all_cells(client):
    db = client.app.state.db
    for i in range(9):
        ledger_items.add(db, "자격증", {"자격증명": f"가짜 자격 {i}", "발급기관": f"가짜 기관 {i}", "취득일": f"2024-0{i % 9 + 1}"})
    db.commit()
    r = client.get("/resume").text
    assert FIND + '"#rmain"' in r
    assert 'data-q="' in r and "가짜 기관 3" in r
    assert 'rtable__add find-off' in r                     # 찾는 동안 「줄 더하기」·빈 묶음은 숨김


def test_materials_and_postings_search(client, tmp_path):
    folder = tmp_path / "취업"
    folder.mkdir()
    for i in range(9):
        make_docx(folder / f"가짜자료{i}.docx")
    client.post("/materials/folder", data={"folder": str(folder)})
    m = client.get("/materials").text
    assert FIND + '"#files"' in m and "input[type=search]" in m   # 찾는 중엔 폴더 감시가 화면을 새로 고치지 않음
    db = client.app.state.db
    for i in range(6):
        db.execute("INSERT INTO postings(company, title, job_family) VALUES (?, ?, ?)", (f"가짜증권{i}", "IB 인턴", "IB"))
    db.commit()
    p = client.get("/").text
    assert FIND + '"#plist"' in p and 'data-q="가짜증권0 IB 인턴 IB' in p
