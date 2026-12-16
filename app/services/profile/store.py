"""기본 정보 저장, 충돌 판단, 확정."""

from __future__ import annotations

import sqlite3

from app.services.profile.extract import LABELS, MULTI_KEYS, SINGLE_KEYS, Field, display_value

NAME_KEYS = ("name", "name_hanja", "name_en")


def delete_for_file(conn: sqlite3.Connection, file_id: int) -> None:
    conn.execute(
        "DELETE FROM profile_fields WHERE source_chunk_id IN (SELECT id FROM chunks WHERE file_id = ?)"
        " AND confirmed_value IS NULL",
        (file_id,),
    )


def save_fields(conn: sqlite3.Connection, fields: list[Field], chunk_id_by_para: dict[int, int]) -> None:
    for f in fields:
        conn.execute(
            "INSERT INTO profile_fields(key, value, source_chunk_id, status) VALUES (?, ?, ?, 'ok')",
            (f.key, f.value, chunk_id_by_para.get(f.para_idx)),
        )


def refresh_statuses(conn: sqlite3.Connection) -> None:
    """출처가 사라진 값은 지우고, 한 사람에게 하나뿐인 값이 파일마다 다르면 충돌로 표시한다."""
    conn.execute("DELETE FROM profile_fields WHERE source_chunk_id IS NULL AND confirmed_value IS NULL")
    _merge_glued(conn)
    for key in SINGLE_KEYS:
        rows = conn.execute("SELECT id, value, confirmed_value FROM profile_fields WHERE key = ?", (key,)).fetchall()
        if not rows:
            continue
        confirmed = next((r["confirmed_value"] for r in rows if r["confirmed_value"] is not None), None)
        if confirmed is not None:
            conn.execute(
                "UPDATE profile_fields SET status = 'confirmed', confirmed_value = ? WHERE key = ?", (confirmed, key)
            )
        elif len({r["value"] for r in rows}) > 1:
            conn.execute("UPDATE profile_fields SET status = 'conflict' WHERE key = ?", (key,))
        else:
            conn.execute("UPDATE profile_fields SET status = 'ok' WHERE key = ?", (key,))
    conn.commit()


# 「Portfolio」+메일처럼 앞에 붙은 낱말도 같은 방법으로 합친다
# 값: 합칠 짧은 쪽의 최소 글자 수
GLUE_KEYS = {"school": 5, "high_school": 6, "major": 4, "email": 8}


def _junk(prefix: str) -> bool:
    """값 앞에 더 붙은 글자가 칸 이름·지역 이름 찌꺼기인가(「교」「학교명」「졸업」「서울」). 「성신」 같은 이름 조각은 아니다."""
    from app.services.profile.extract import LABEL_WORDS, REGIONS, _PREFIX_RE
    while prefix:
        if any(w.endswith(prefix) for w in LABEL_WORDS + REGIONS):   # 앞 칸 이름의 끝 글자(「학교」의 「교」)
            return True
        m = _PREFIX_RE.match(prefix)
        if not m:
            return False
        prefix = prefix[m.end():]
    return True


def _merge_glued(conn: sqlite3.Connection) -> None:
    """한 값이 다른 값 끝과 같으면 하나로 합친다. 더 붙은 앞 글자가 칸 이름 찌꺼기면 짧은 쪽으로
    (「교성신여자대학교」 → 「성신여자대학교」), 이름 조각이면 긴 쪽으로(「성신 여자대학교」를 띄어 읽어 생긴
    「여자대학교」 → 「성신여자대학교」)."""
    for key, least in GLUE_KEYS.items():
        values = {r[0] for r in conn.execute(
            "SELECT DISTINCT value FROM profile_fields WHERE key = ? AND confirmed_value IS NULL", (key,))}
        for v in sorted(values, key=len, reverse=True):
            for o in sorted((o for o in values if o != v and v.endswith(o) and len(o) >= least), key=len):
                # 메일 앞에 붙은 낱말(「Portfolio」)은 늘 찌꺼기
                old, new = (v, o) if key == "email" or _junk(v[: len(v) - len(o)]) else (o, v)
                conn.execute("UPDATE profile_fields SET value = ? WHERE key = ? AND value = ? AND confirmed_value IS NULL",
                             (new, key, old))
                break


def confirm(conn: sqlite3.Connection, field_id: int) -> None:
    row = conn.execute("SELECT key, value FROM profile_fields WHERE id = ?", (field_id,)).fetchone()
    if row is None:
        raise KeyError(field_id)
    conn.execute(
        "UPDATE profile_fields SET status = 'confirmed', confirmed_value = ? WHERE key = ?", (row["value"], row["key"])
    )
    conn.commit()


# 동생이 직접 고칠 수 있는 칸. 병역처럼 여러 칸을 묶은 값은 고르기·되돌리기만 한다
EDITABLE_KEYS = tuple(k for k in SINGLE_KEYS if k != "military")


def set_value(conn: sqlite3.Connection, key: str, value: str) -> None:
    """동생이 직접 적은 값. 파일을 다시 읽어도 이 값이 이긴다."""
    if key not in EDITABLE_KEYS:
        raise KeyError(key)
    value = value.strip()
    if key == "phone":
        value = "".join(ch for ch in value if ch.isdigit())
    if not value:
        raise ValueError("값을 적어 주세요.")
    if conn.execute("SELECT 1 FROM profile_fields WHERE key = ?", (key,)).fetchone() is None:
        conn.execute("INSERT INTO profile_fields(key, value, status, confirmed_value) VALUES (?, ?, 'confirmed', ?)",
                     (key, value, value))
    conn.execute("UPDATE profile_fields SET status = 'confirmed', confirmed_value = ? WHERE key = ?", (value, key))
    conn.commit()


def unconfirm(conn: sqlite3.Connection, key: str) -> None:
    """「직접 고름」을 풀고 자료에서 읽은 값으로 되돌린다. 자료마다 다르면 다시 「확인이 필요해요」로 간다."""
    conn.execute("UPDATE profile_fields SET confirmed_value = NULL WHERE key = ?", (key,))
    refresh_statuses(conn)


def known_names(conn: sqlite3.Connection) -> list[str]:
    rows = conn.execute(
        "SELECT DISTINCT COALESCE(confirmed_value, value) FROM profile_fields WHERE key IN (?, ?, ?)", NAME_KEYS
    )
    return sorted({r[0] for r in rows if r[0]}, key=len, reverse=True)


def mask_names_everywhere(conn: sqlite3.Connection, names: list[str]) -> int:
    """이름을 새로 알게 되면 이미 저장된 문단에서도 가린다."""
    changed = 0
    for name in names:
        if len(name) < 2:
            continue
        cur = conn.execute(
            "UPDATE chunks SET text_clean = replace(text_clean, ?, '[이름]'), masked = 1 WHERE instr(text_clean, ?) > 0",
            (name, name),
        )
        changed += cur.rowcount
    conn.commit()
    return changed


def profile_view(conn: sqlite3.Connection) -> dict:
    """화면용: 확인이 필요한 값(충돌)과 확인된 값."""
    rows = conn.execute(
        """SELECT p.id, p.key, p.value, p.status, p.confirmed_value, f.path
           FROM profile_fields p
           LEFT JOIN chunks c ON c.id = p.source_chunk_id
           LEFT JOIN source_files f ON f.id = c.file_id
           ORDER BY p.id"""
    ).fetchall()
    conflicts: dict[str, list[dict]] = {}
    fields: list[dict] = []
    seen_single: set[str] = set()
    seen_multi: set[tuple[str, str]] = set()
    order = {k: i for i, k in enumerate(SINGLE_KEYS + MULTI_KEYS)}

    for r in rows:
        key = r["key"]
        if r["status"] == "conflict":
            conflicts.setdefault(key, [])
            if all(o["value"] != r["value"] for o in conflicts[key]):
                conflicts[key].append({
                    "id": r["id"], "value": r["value"], "display": display_value(key, r["value"]),
                    "source": (r["path"] or "").replace("\\", "/").rsplit("/", 1)[-1],
                })
            continue
        value = r["confirmed_value"] if r["status"] == "confirmed" else r["value"]
        if key in SINGLE_KEYS:
            if key in seen_single:
                continue
            seen_single.add(key)
        else:
            if (key, value) in seen_multi:
                continue
            seen_multi.add((key, value))
        fields.append({"key": key, "label": LABELS.get(key, key), "display": display_value(key, value),
                       "value": value, "confirmed": r["status"] == "confirmed",
                       "editable": key in EDITABLE_KEYS})

    from app.services.profile import credentials
    cr = credentials.all_items(conn)
    fields = [f for f in fields if f["key"] not in ("cert", "lang")]   # 규칙 값은 표 머리글이 섞여 보여 주지 않는다
    creds = None
    if cr is not None:
        def ym(d: str) -> str:
            return d[:7].replace("-", ".") if d else ""
        certs = sorted(cr["certs"], key=lambda c: c.get("date") or "", reverse=True)
        langs = sorted(cr["langs"], key=lambda c: c.get("date") or "", reverse=True)
        creds = {
            "certs": [{"name": c["name"], "issuer": c.get("issuer", ""), "date": ym(c.get("date", "")),
                       "mine": bool(c.get("user"))} for c in certs],
            "langs": [{"test": c["test"], "score": c["score"], "date": ym(c.get("date", "")),
                       "mine": bool(c.get("user"))} for c in langs],
        }
    fields.sort(key=lambda f: order.get(f["key"], 99))
    return {
        "cred_pending": cr is None,
        "creds": creds,
        "fields": fields,
        "conflicts": [{"key": k, "label": LABELS.get(k, k), "options": v} for k, v in conflicts.items()],
    }


def rebuild_if_stale(conn: sqlite3.Connection) -> bool:
    """기본 정보 규칙(extract.VERSION)이 바뀌었으면, 이미 읽은 파일의 원문 사본에서 다시 뽑는다.
    파일을 다시 읽지 않는다. 동생이 고른 값(confirmed)은 그대로 둔다."""
    from app.db.settings import get_setting, set_setting
    from app.services.profile.extract import VERSION, extract_fields
    if get_setting(conn, "profile.version") == VERSION:
        return False
    conn.execute("DELETE FROM profile_fields WHERE confirmed_value IS NULL")
    for f in conn.execute("SELECT file_id, text FROM source_texts").fetchall():
        paras = (f["text"] or "").split("\n\n")
        chunks = [r[0] for r in conn.execute("SELECT id FROM chunks WHERE file_id = ? ORDER BY para_idx", (f["file_id"],))]
        if not chunks:
            continue
        idx_to_chunk = {i: chunks[i] if len(chunks) == len(paras) else chunks[0] for i in range(len(paras))}
        save_fields(conn, extract_fields(list(enumerate(paras))), idx_to_chunk)
    set_setting(conn, "profile.version", VERSION)
    refresh_statuses(conn)
    return True
