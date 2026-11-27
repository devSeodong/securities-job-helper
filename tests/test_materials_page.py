from tests.fixtures import make_docx


def test_materials_flow(client, tmp_path):
    folder = tmp_path / "취업"
    folder.mkdir()
    make_docx(folder / "지원서.docx")

    r = client.post("/materials/folder", data={"folder": str(folder)})
    assert r.status_code == 200
    assert "새로 읽은 파일 1개" in r.text
    assert "자료 1개에서 문단" in r.text
    assert "지원서" in r.text and "/materials/files/" in r.text

    r = client.post("/materials/rescan")
    assert "새로 읽은 파일 0개" in r.text


def test_missing_folder_shows_error(client, tmp_path):
    r = client.post("/materials/folder", data={"folder": str(tmp_path / "없음")})
    assert "폴더를 찾을 수 없어요" in r.text


def test_rescan_without_folder(client):
    r = client.post("/materials/rescan")
    assert "먼저 취업 폴더를 골라 주세요" in r.text
