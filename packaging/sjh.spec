# PyInstaller 설정. 윈도우에서: pyinstaller packaging/sjh.spec  → dist/증권사취업도우미/증권사취업도우미.exe
# 실행 파일·바로 가기·작업 표시줄에 보이는 아이콘은 packaging/icon.ico(맥은 icon.icns).
# 노션 공개 통합 정보(app/notion_oauth.json, 깃 제외)가 있으면 같이 묶는다.
import sys
from pathlib import Path

ROOT = Path(SPECPATH).parent
APP = ROOT / "app"
NAME = "증권사취업도우미"
ICON = str(ROOT / "packaging" / ("icon.icns" if sys.platform == "darwin" else "icon.ico"))

datas = [(str(APP / d), f"app/{d}") for d in ("templates", "static", "db/migrations", "extension") if (APP / d).exists()]
if (APP / "notion_oauth.json").exists():
    datas.append((str(APP / "notion_oauth.json"), "app"))

a = Analysis([str(APP / "main.py")], pathex=[str(ROOT)], datas=datas,
             hiddenimports=["uvicorn.logging", "uvicorn.loops.auto", "uvicorn.protocols.http.auto",
                            "uvicorn.protocols.websockets.auto", "uvicorn.lifespan.on"])
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name=NAME, icon=ICON, console=False)
coll = COLLECT(exe, a.binaries, a.datas, name=NAME)
if sys.platform == "darwin":
    app = BUNDLE(coll, name=f"{NAME}.app", icon=ICON)
