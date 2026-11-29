"""F-15 HWP 양식: kordoc 으로 HWPX 로 바꿔 채운다. kordoc 이 없는 PC 에선 HWPX 로 저장하라고 안내한다."""

import os
import shutil
from pathlib import Path

import pytest

from app.services.forms import hwp, store
from app.services.forms.doc import FormError
from tests.fixtures import FAKE_NAME

FORM = Path(__file__).parent / "assets" / "kordoc_form.hwp"
HAS_KORDOC = shutil.which("kordoc") is not None
if os.environ.get("SJH_REQUIRE_KORDOC") and not HAS_KORDOC:
    raise RuntimeError("SJH_REQUIRE_KORDOC=1 인데 kordoc 이 없어요")


def _posting(db):
    db.execute("INSERT INTO postings(id, company, title) VALUES (1, '가나증권', '인턴')")
    db.execute("INSERT INTO profile_fields(key, value) VALUES ('name', ?)", (FAKE_NAME,))
    db.commit()


def test_no_converter_asks_for_hwpx(db, tmp_path, monkeypatch):
    _posting(db)
    monkeypatch.setattr(hwp, "kordoc_cmd", lambda: None)
    with pytest.raises(FormError, match="HWPX"):
        store.add_form(db, tmp_path, 1, "양식.hwp", FORM.read_bytes(), provider=None)


@pytest.mark.skipif(not HAS_KORDOC, reason="kordoc 이 없음(npm i -g kordoc)")
def test_hwp_form_converted_and_filled(db, tmp_path, monkeypatch):
    from app.services.forms import mapping
    _posting(db)
    monkeypatch.setattr(mapping, "ai_map", lambda *a, **k: {})
    fid = store.add_form(db, tmp_path, 1, "입사지원서.hwp", FORM.read_bytes())
    f = db.execute("SELECT format, file_path, name FROM forms WHERE id = ?", (fid,)).fetchone()
    assert f["format"] == "hwpx" and f["file_path"].endswith(".hwpx") and f["name"] == "입사지원서.hwp"
    labels = [r["label"] for r in store.view(db, fid)["rows"]]
    assert labels[:4] == ["성명", "생년월일", "휴대폰", "이메일"] and "자격증명 2" in labels
    out = store.fill(db, tmp_path / "outputs", fid)
    assert out["path"].suffix == ".hwpx" and out["written"] >= 1
    from app.services.forms import doc
    assert FAKE_NAME in doc.cell_texts(out["path"]).values()
