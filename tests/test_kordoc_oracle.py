"""읽기 누락 검사: kordoc(별도 판독기)이 읽은 단어가 우리 결과에도 모두 있는지 본다.

kordoc 은 Node 프로그램이라 앱에는 넣지 않고 테스트에서만 쓴다.
`kordoc` 명령이 있거나 KORDOC_BIN 이 있으면 돌고, 없으면 건너뛴다.
CI 는 SJH_REQUIRE_KORDOC=1 로 반드시 돌린다 (.github/workflows/test.yml).
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from app.services.ingest.extract import extract
from tests.fixtures import make_docx, make_group_pptx, make_hwpx, make_tricky_docx, make_tricky_hwpx

ASSETS = Path(__file__).parent / "assets"
TOKEN = re.compile(r"[가-힣A-Za-z0-9]{2,}")


def _kordoc_cmd() -> list[str] | None:
    exe = os.environ.get("KORDOC_BIN") or shutil.which("kordoc")
    return [exe] if exe else None


KORDOC = _kordoc_cmd()
if KORDOC is None and os.environ.get("SJH_REQUIRE_KORDOC") != "1":
    pytest.skip("kordoc 이 없어 비교 검사를 건너뛰어요", allow_module_level=True)


def kordoc_words(path: Path) -> set[str]:
    assert KORDOC, "SJH_REQUIRE_KORDOC=1 인데 kordoc 명령이 없어요"
    out = subprocess.run(KORDOC + [str(path)], capture_output=True, text=True,
                         encoding="utf-8", timeout=180)
    assert out.returncode == 0, out.stderr[-500:]
    md = out.stdout
    md = re.sub(r"!\[[^\]]*\]\([^)]*\)", " ", md)  # 그림
    md = re.sub(r"\]\([^)]*\)", "] ", md)  # 링크 주소
    md = re.sub(r"<[^>]+>", " ", md)  # 표 HTML 태그
    md = re.sub(r"\[\^[^\]]*\]", " ", md)  # 각주 표시
    return set(TOKEN.findall(md))


CASES = {
    "기본.docx": make_docx,
    "까다로운.docx": make_tricky_docx,
    "기본.hwpx": make_hwpx,
    "까다로운.hwpx": make_tricky_hwpx,
    "그룹.pptx": make_group_pptx,
}
KINDS = {".docx": "docx", ".hwpx": "hwpx", ".hwp": "hwp", ".pptx": "etc", ".pdf": "pdf"}


@pytest.mark.parametrize("name", list(CASES) + ["kordoc_made.hwp"])
def test_no_word_kordoc_reads_is_missing(tmp_path, name):
    path = CASES[name](tmp_path / name) if name in CASES else ASSETS / name
    ours = re.sub(r"\s+", "", "\n".join(b.text for b in extract(path, KINDS[path.suffix])))
    missing = sorted(w for w in kordoc_words(path) if w not in ours)
    assert not missing, f"{name}: 우리 판독기가 놓친 단어 {missing[:20]}"
