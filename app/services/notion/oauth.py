"""F-28 노션 버튼 로그인 (공개 통합 OAuth).

설정에서 「노션으로 로그인」을 누르면 노션 공식 권한 화면이 열리고, 동생이 올릴 페이지를 골라 허용한다.
노션이 127.0.0.1 의 콜백 주소로 돌려보내면 앱이 code 를 토큰으로 바꿔 keyring 에만 둔다.

공개 통합의 client_id / client_secret 은 앱을 만드는 사람이 넣는다. 순서대로 찾는다:
  환경 변수 SJH_NOTION_CLIENT_ID / SJH_NOTION_CLIENT_SECRET
  > 데이터 폴더의 notion_oauth.json
  > 실행 파일에 같이 묶은 app/notion_oauth.json (깃에는 올리지 않는다)
노션 개발자 화면에 등록할 리디렉션 주소: http://localhost:47615/settings/notion/callback
(노션은 IP 주소를 받지 않아서 127.0.0.1 대신 localhost. 포트는 app.main.PREFERRED_PORT)
"""

from __future__ import annotations

import base64
import json
import os
import secrets
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlencode

import httpx

from app.config import resource_dir

AUTHORIZE_URL = "https://api.notion.com/v1/oauth/authorize"
TOKEN_URL = "https://api.notion.com/v1/oauth/token"
REDIRECT_PATH = "/settings/notion/callback"
CONFIG_NAME = "notion_oauth.json"


@dataclass(frozen=True)
class OAuthApp:
    client_id: str
    client_secret: str


def load_app(data_dir: Path | None = None) -> OAuthApp | None:
    cid, sec = os.environ.get("SJH_NOTION_CLIENT_ID"), os.environ.get("SJH_NOTION_CLIENT_SECRET")
    if cid and sec:
        return OAuthApp(cid, sec)
    for p in ([data_dir / CONFIG_NAME] if data_dir else []) + [resource_dir() / CONFIG_NAME]:
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if d.get("client_id") and d.get("client_secret"):
            return OAuthApp(d["client_id"], d["client_secret"])
    return None


def redirect_uri(base_url: str) -> str:
    """노션은 IP 주소 리디렉션을 거절한다. 127.0.0.1 은 localhost 로 바꾼다(노션에는 localhost 주소를 등록)."""
    return base_url.rstrip("/").replace("://127.0.0.1", "://localhost") + REDIRECT_PATH


def new_state() -> str:
    return secrets.token_urlsafe(24)


def authorize_url(app: OAuthApp, redirect_uri: str, state: str) -> str:
    return AUTHORIZE_URL + "?" + urlencode({
        "client_id": app.client_id, "response_type": "code", "owner": "user",
        "redirect_uri": redirect_uri, "state": state,
    })


def _token_request(app: OAuthApp, body: dict, transport: httpx.BaseTransport | None) -> dict:
    from app.services.notion.export import NOTION_VERSION, NotionError
    basic = base64.b64encode(f"{app.client_id}:{app.client_secret}".encode()).decode()
    try:
        with httpx.Client(timeout=30, transport=transport) as c:
            r = c.post(TOKEN_URL, json=body, headers={"Authorization": f"Basic {basic}", "Notion-Version": NOTION_VERSION})
    except httpx.HTTPError as e:
        raise NotionError("노션에 연결하지 못했어요. 인터넷 연결을 확인해 주세요.") from e
    if r.status_code >= 400:
        try:
            err = r.json().get("error", "")
        except ValueError:
            err = ""
        raise NotionError(f"노션 로그인을 마치지 못했어요. 다시 눌러 주세요. ({r.status_code} {err})".replace(" )", ")"))
    return r.json()


def exchange_code(app: OAuthApp, code: str, redirect_uri: str, transport: httpx.BaseTransport | None = None) -> dict:
    return _token_request(app, {"grant_type": "authorization_code", "code": code, "redirect_uri": redirect_uri}, transport)


def refresh(app: OAuthApp, refresh_token: str, transport: httpx.BaseTransport | None = None) -> dict:
    return _token_request(app, {"grant_type": "refresh_token", "refresh_token": refresh_token}, transport)
