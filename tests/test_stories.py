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
    assert "1차 면접은 PT" in s["body"] and "[이미지 글자]\n이미지 속 글" in s["body"]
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


GARBLE = "네이버 카페여* 근융시 수 피 접털시l무뎥02602,0? |준1/ 네이늬 카페에서•은행치|용• 시 1 위팉0%-rJ2.田 기준) /나이버기긔|에세전신세무회계| <i|페랭한수으구 점털시1위다&)&"
BANNER = "9년 연속 네이버 취업카페 금융권 취업 & 자격증 준비하는 대표카페 1위"
ANSWER = "IBK 청년인턴으로 영업점에서 창구 업무를 보조하며 고객과의 신뢰를 지키겠습니다."


def test_images_in_place_and_tidy(db, paths):
    """이미지 글자는 그 이미지 자리에, 엉망으로 읽힌 문단은 빼고, 빈 줄은 하나로. 화면은 이미지 글자를 따로(작게) 그린다."""
    text = "○ 기업명 :  ibk 기업은행 \u00a0\n\n\n\n\n○ 자소서 원문 :  \n\n\n\n⟦IMG:1⟧\n\n\n\n\n* 게시글의 저작권은 카페에 있어요\n⟦IMG:0⟧\n"
    sid, _ = stories.save(db, paths.data_dir, URL, "기업은행 합격 자소서", text, [[BANNER, GARBLE], [ANSWER]])
    body = stories.get(db, sid)["body"]
    assert "\n\n\n" not in body and "\u00a0" not in body and "⟦" not in body
    assert body.index("자소서 원문") < body.index(ANSWER) < body.index("저작권")      # 답은 「자소서 원문」 바로 밑
    assert BANNER in body and "접털시" not in body
    parts = stories.sections(db, stories.get(db, sid))
    assert [p["kind"] for p in parts] == ["text", "image", "text", "image"]
    assert parts[1]["text"] == ANSWER and parts[0]["text"].endswith("○ 자소서 원문 :")
    # 같은 카페의 다른 수기에도 똑같이 나온 이미지 글자는 배너라 두 수기 모두에서 뺀다
    sid2, _ = stories.save(db, paths.data_dir, URL + "/2", "다른 합격 후기", "면접 후기를 정리했어요. ⟦IMG:0⟧ 끝", [[BANNER, "PT 면접은 20분이었어요."]])
    for i in (sid, sid2):
        assert BANNER not in " ".join(p["text"] for p in stories.sections(db, stories.get(db, i)))
    assert "PT 면접은 20분" in " ".join(p["text"] for p in stories.sections(db, stories.get(db, sid2)))
    # 다른 사이트 수기는 견주지 않는다
    sid3, _ = stories.save(db, paths.data_dir, "https://blog.example.com/1", "블로그 후기", "블로그에 남긴 후기예요. " * 3, [[BANNER]])
    assert BANNER in stories.sections(db, stories.get(db, sid3))[-1]["text"]


def test_old_body_shows_caption(db, paths, client):
    """예전 모양(본문 맨 뒤 「[글 속 이미지 글자]」)도 화면에선 빈 줄을 줄이고 이미지 글자를 따로 그린다."""
    old = "본문 첫 줄\n\n\n\n\n둘째 줄\n\n[글 속 이미지 글자]\n" + BANNER + "\n\n" + GARBLE + "\n\n[첨부: a.pdf]\n첨부 글"
    sid = db.execute("INSERT INTO success_stories(url, title, body) VALUES (?, '옛 수기', ?)", (URL, old)).lastrowid
    db.commit()
    parts = stories.sections(db, stories.get(db, sid))
    assert [(p["kind"], p["text"]) for p in parts] == [("text", "본문 첫 줄\n\n둘째 줄"), ("image", BANNER), ("file", "첨부 글")]
    r = client.get(f"/stories/{sid}")
    assert "이미지에서 읽은 글" in r.text and "첨부 · a.pdf" in r.text and "접털시" not in r.text
