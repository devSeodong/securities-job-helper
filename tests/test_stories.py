"""합격 수기(F-30): 확장이 보낸 글·첨부 저장, 회사 묶기, 화면. 가짜 글·가짜 PDF 만 쓴다."""

import base64

from app.routes import ext as ext_routes
from app.services import stories
from tests.fixtures import make_pdf

H = {"X-SJH": "1", "Origin": ext_routes.ORIGIN}
URL = "https://cafe.example.com/club/123"


def test_save_text_and_pdf(db, paths, tmp_path):
    db.execute("INSERT INTO postings(company, title) VALUES ('가나증권', '신입')")
    db.commit()
    pdf = make_pdf(tmp_path / "x.pdf", ["가나증권 최종 합격 수기", "1차 면접은 PT 였어요"]).read_bytes()
    sid, msg = stories.save(db, paths.data_dir, URL, "가나증권 IB 최종합격 후기 : 네이버 카페", "면접 분위기는 편했어요. " * 5,
                            ["이미지 속 글"], [("ArticleFileDownload", pdf), ("login", b"<!DOCTYPE html><html>")])
    s = stories.get(db, sid)
    assert s["title"] == "가나증권 IB 최종합격 후기" and s["company"] == "가나증권"
    assert "1차 면접은 PT" in s["body"] and "[글 속 이미지 글자]" in s["body"]
    assert [f["name"] for f in s["files"]] == ["ArticleFileDownload.pdf"]                  # 로그인 화면은 버림
    assert (paths.data_dir / "stories" / str(sid) / "ArticleFileDownload.pdf").exists()
    assert "첨부 1개도" in msg and "가나증권" in msg
    # 같은 주소를 다시 저장하면 하나로, 같은 첨부는 한 번만
    sid2, msg = stories.save(db, paths.data_dir, URL, "가나증권 IB 최종합격 후기", "면접 분위기는 편했어요. " * 5, [], [("ArticleFileDownload", pdf)])
    assert sid2 == sid and "이미 저장한 수기" in msg and len(stories.get(db, sid)["files"]) == 1
    # 남의 경험이라 장부에는 안 들어간다
    assert db.execute("SELECT COUNT(*) FROM experiences").fetchone()[0] == 0
    assert stories.all_stories(db, "가나 증권")[0]["id"] == sid


def test_ext_story_and_append(client, tmp_path):
    pdf = make_pdf(tmp_path / "x.pdf", ["PT interview notes from the final round"]).read_bytes()
    r = client.post("/ext/story", headers=H, json={"url": URL, "title": "합격 후기", "text": "서류부터 최종까지 정리했어요. " * 3, "failed": 1})
    assert r.status_code == 200 and "받지 못한 첨부 1개" in r.json()["msg"]
    sid = r.json()["sid"]
    r = client.post("/ext/story", headers=H, json={"append": True, "files": [{"name": "후기.pdf", "data": base64.b64encode(pdf).decode()}]})
    assert r.json()["sid"] == sid and "첨부를 붙였어요" in r.json()["msg"]
    r = client.get(f"/stories/{sid}")
    assert "PT interview notes" in r.text and "후기.pdf" in r.text
    assert client.get(f"/stories/{sid}/files/후기.pdf").content == pdf
    r = client.post(f"/stories/{sid}/company", data={"company": "다라전자"}, follow_redirects=True)
    assert "다라전자" in r.text
    r = client.get("/companies")
    assert "합격 수기 1건" in r.text and "합격 후기" in r.text
    r = client.post(f"/stories/{sid}/delete", follow_redirects=True)
    assert "지웠어요" in r.text


def test_ext_story_rejects_other_origin(client):
    r = client.post("/ext/story", headers={"X-SJH": "1", "Origin": "https://evil.example"}, json={"url": URL})
    assert r.status_code == 403
