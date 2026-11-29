"""앱 전용 크롬 창 하나. Playwright 동기 API 는 만든 스레드에서만 써야 해서, 창을 다루는 일은 모두
전용 스레드 하나에 줄 세워 맡긴다. 로그인 세션은 데이터 폴더 `browser/` 프로필에 남고, 비밀번호는 앱이 모른다."""

from __future__ import annotations

import os
import queue
import threading
from concurrent.futures import Future
from pathlib import Path
from typing import Callable


MISSING = ("창을 여는 도구(Playwright)가 아직 깔리지 않았어요. 앱 폴더에서 pip install -e . 을 한 번 실행하고 "
           "앱을 다시 켜 주세요.")


class BrowserError(RuntimeError):
    pass


def default_launcher(profile: Path):
    def launch(p):
        opts = dict(headless=False, no_viewport=True, args=["--disable-blink-features=AutomationControlled"])
        if exe := os.environ.get("SJH_CHROME"):
            return p.chromium.launch_persistent_context(str(profile), executable_path=exe, **opts)
        try:   # 동생 PC 에 깔린 크롬
            return p.chromium.launch_persistent_context(str(profile), channel="chrome", **opts)
        except Exception:
            try:
                return p.chromium.launch_persistent_context(str(profile), channel="msedge", **opts)
            except Exception:
                return p.chromium.launch_persistent_context(str(profile), **opts)
    return launch


class Session:
    def __init__(self, launcher: Callable):
        self._launcher = launcher
        self._q: queue.Queue = queue.Queue()
        self._thread: threading.Thread | None = None
        self.ctx = None

    def _run(self) -> None:
        try:
            from playwright.sync_api import sync_playwright
        except ImportError as e:   # pragma: no cover - 설치 문제
            err = BrowserError(MISSING)
            while True:
                fn, fut = self._q.get()
                fut.set_exception(err)
        with sync_playwright() as p:
            while True:
                fn, fut = self._q.get()
                if fn is None:
                    break
                try:
                    if not self._alive():
                        self.ctx = self._launcher(p)
                        same_tab(self.ctx)
                    fut.set_result(fn(self.ctx))
                except Exception as e:   # 창을 닫았거나 사이트가 막은 경우
                    fut.set_exception(e)
            if self.ctx is not None:
                try:
                    self.ctx.close()
                except Exception:
                    pass

    def _alive(self) -> bool:
        """동생이 창을 닫았으면 다시 연다. 프로필이 잠겨 있으니 살아 있는 창은 새로 띄우지 않는다."""
        if self.ctx is None:
            return False
        try:
            if not self.ctx.pages:
                self.ctx.new_page()
            return True
        except Exception:
            try:
                self.ctx.close()
            except Exception:
                pass
            self.ctx = None
            return False

    def call(self, fn: Callable, timeout: float = 90):
        if self._thread is None or not self._thread.is_alive():
            self._thread = threading.Thread(target=self._run, name="sjh-browser", daemon=True)
            self._thread.start()
        fut: Future = Future()
        self._q.put((fn, fut))
        return fut.result(timeout)

    def is_open(self) -> bool:
        return self.ctx is not None and self._thread is not None and self._thread.is_alive()

    def close(self) -> None:
        if self._thread and self._thread.is_alive():
            self._q.put((None, None))


_SESSION: Session | None = None
_LOCK = threading.Lock()


def session(data_dir: Path) -> Session:
    global _SESSION
    with _LOCK:
        if _SESSION is None:
            profile = Path(data_dir) / "browser"
            profile.mkdir(parents=True, exist_ok=True)
            _SESSION = Session(default_launcher(profile))
        return _SESSION


def set_session(s: Session | None) -> None:
    """테스트용."""
    global _SESSION
    _SESSION = s


# 공고 모음 사이트(링커리어 등)는 공고를 새 탭(target=_blank)으로 연다. 자동으로 띄운 크롬은 새 탭을 새 창으로
# 띄워서 동생이 창을 오가야 했다. 그래서 링크는 같은 탭에서 열게 바꾼다. 지원서처럼 쓰던 칸이 있는 화면은
# 그 화면을 떠나면 적은 게 날아가니 건드리지 않는다(긴 글 칸·비밀번호 칸이 있거나 입력 칸이 5개 이상).
# window.open 은 그대로 둔다(주소 검색 같은 팝업이 opener 로 값을 돌려준다).
SAME_TAB_JS = """
(() => {
  if (window.__sjhSameTab) return; window.__sjhSameTab = true;
  const busyForm = () => document.querySelector('textarea, input[type=password]')
    || document.querySelectorAll('input:not([type=hidden]):not([type=search]), select').length >= 5;
  document.addEventListener('click', e => {
    if (e.button !== 0 || e.ctrlKey || e.metaKey || e.shiftKey) return;
    const a = e.target.closest && e.target.closest('a[target]');
    if (!a || a.target === '_self' || !/^(https?|file):/.test(a.href) || busyForm()) return;
    a.target = '_self';
  }, true);
})();
"""


def same_tab(ctx) -> None:
    try:
        ctx.add_init_script(SAME_TAB_JS)
        for pg in ctx.pages:
            pg.evaluate(SAME_TAB_JS)
    except Exception:   # 창이 막 닫혔거나 빈 탭
        pass


def current_page(ctx):
    """동생이 지금 보고 있는 탭: 빈 탭이 아닌 마지막 탭."""
    pages = [p for p in ctx.pages if not p.is_closed()]
    if not pages:
        return ctx.new_page()
    real = [p for p in pages if p.url not in ("about:blank", "chrome://newtab/")]
    return (real or pages)[-1]
