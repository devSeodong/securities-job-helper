"""F-16 웹 지원서 화면 지도: AI 가 화면 전체 개요를 한 번 읽고 「무엇이 무엇인지」 정한다.

칸 모양마다 규칙을 붙이는 대신(땜질), 화면의 덩어리·칸·단추 개요(값 없음)를 AI 에 보여 주고 지도를 받는다.
- 칸 → 장부의 무엇(기본 정보 키, 또는 이력 묶음.칸). 몇 번째 줄인지는 앱이 화면 순서로 센다
- 반복 덩어리 → 장부 묶음, 줄을 늘리는 방법(add_button: 「+」를 누르고 채움 / entry_save: 「구분」을 고르고 채운 뒤
  덩어리 안 「입력사항 저장」 꼴 단추로 한 줄씩 쌓음), 그 단추, 그 구분 칸
- 절대 누르면 안 되는 단추(제출·다음·임시 저장 …)
앱은 이 지도대로 장부 값을 넣는다. 값(이름·연락처·자격증 이름 …)은 AI 에 보내지 않는다. 화면 글 속 내 값은 가린다.
같은 모양 화면은 답을 기억해(프롬프트가 같으면 캐시) AI 를 다시 부르지 않는다.
AI 가 없거나 실패하면 지도 없이 지금까지의 규칙(web.plan)만 쓴다.
"""

from __future__ import annotations

import re
import sqlite3
from dataclasses import dataclass, field

from app.services.llm.client import LLMError, complete_json, pick_provider

FORMMAP_VERSION = "formmap-v2-context"
ROW_BTN_RE = re.compile(r"^\s*(?:[+＋]\s*)?(?:[가-힣A-Za-z]{1,8}\s*)?(?:추가|등록|저장)(?:하기)?\s*$|^\s*[+＋]\s*$")
NEVER_BTN_RE = re.compile(r"제출|지원\s*하기|다음|임시|최종|완료|확인|취소|삭제|이전|로그|submit|next|draft", re.I)
REPEATS = ("none", "add_button", "entry_save")
DATE_RE = re.compile(r"(19|20)\d{2}\s*[.\-/년]\s*\d{1,2}(\s*[.\-/월]\s*\d{1,2})?")
# 지도에 늘 보여 주는 이력 묶음(장부에 줄이 없어도 「비어 있어요」를 바로 말할 수 있게). 장부에 줄이 있는 묶음은 더한다
CORE = ("고등학교", "대학교", "대학원", "직장경력", "인턴경력", "아르바이트", "자격증", "공인외국어시험", "수상", "교육이수",
        "대외활동", "봉사활동", "동아리", "프로젝트", "컴퓨터활용", "해외경험", "어학연수", "병역사항", "보훈사항", "장애사항",
        "취미", "특기", "희망연봉", "희망근무지역")

PROMPT = """너는 채용 지원서 화면을 읽고 「화면 지도」를 만든다. 아래는 화면 개요다. 칸에 적힌 값은 없다(이름표·안내 글·보기만).
[G번호] 는 화면 덩어리(안쪽으로 들여 씀), F번호는 입력 칸, B번호는 단추, 「글:」은 화면에 보이는 글이다.

할 일:
1. fields: 칸마다 지원자 자료의 무엇을 넣는 칸인지. 기본 정보 키(아래 목록의 영어 키) 또는 「이력 묶음.칸」(아래 목록의 이름 그대로).
   여러 줄이 반복되는 덩어리의 칸도 묶음.칸만 적는다(몇 번째 줄인지는 앱이 센다). 모르거나 맞는 것이 없으면 null.
   자기소개서 문항(긴 글)은 null. 동의·서약·비밀번호·파일은 null.
2. groups: 장부의 이력 묶음 하나 이상을 받는 덩어리마다 하나.
   - box: 그 덩어리 G번호, ledger: 받는 이력 묶음 이름들(「자격증/수상」이면 ["자격증", "수상"])
   - repeat: 줄을 늘리는 방법. "add_button" = 「+」「추가」를 누르면 빈 줄이 생기고 거기에 적는 꼴,
     "entry_save" = 구분을 고르면 칸이 나오고 다 적은 뒤 덩어리 안 「입력사항 저장」「등록」 같은 단추를 눌러야 한 줄이 쌓이는 꼴,
     "none" = 줄이 고정
   - button: add_button·entry_save 일 때 그 덩어리 안의 그 단추 B번호(없으면 null). 제출·다음·임시 저장 단추는 절대 아님
   - gate: entry_save 에서 「구분」처럼 어떤 이력 묶음을 적을지 고르는 칸 F번호(없으면 null)
   - gate_words: 이력 묶음 이름 → 그 구분 칸에서 고를 보기 글로 보이는 말(모르면 묶음 이름 그대로)
3. never: 지원서를 내거나 다음 화면으로 가거나 임시 저장하는 단추 B번호들.

JSON 하나만: {{"fields": {{"F1": "name", "F2": "자격증.자격증명", "F3": null}}, "groups": [{{"box": "G4", "ledger": ["자격증"], "repeat": "entry_save", "button": "B2", "gate": "F5", "gate_words": {{"자격증": "자격증"}}}}], "never": ["B9"]}}

기본 정보 키:
{singles}

이력 묶음(묶음: 칸·칸 …):
{sections}

화면 개요:
{outline}
"""

COLS_PROMPT = """채용 지원서의 한 덩어리에 「{sec}」 한 줄을 적는다. 칸 이름표마다 장부 「{sec}」의 어느 칸인지 골라 줘.
맞는 칸이 없으면 null. 값은 없고 이름표만 있다.
장부 칸: {cols}
칸 이름표:
{labels}
JSON 하나만: {{"1": "칸 이름", "2": null}}"""


@dataclass
class Group:
    box: str
    ledger: list[str]
    repeat: str = "none"
    button: str | None = None       # 확장이 누를 단추 표시(data-sjh-btn)
    gate: str | None = None         # 구분 칸 sjh
    gate_words: dict[str, list[str]] = field(default_factory=dict)
    fields: list[str] = field(default_factory=list)   # 이 덩어리 안 칸 sjh


@dataclass
class FormMap:
    fields: dict[str, str | tuple[str, str] | None] = field(default_factory=dict)   # sjh → 키 / (묶음, 칸) / None(모름)
    groups: list[Group] = field(default_factory=list)
    never: set[str] = field(default_factory=set)
    box_of: dict[str, str] = field(default_factory=dict)   # sjh → 덩어리

    def group_of(self, sjh: str) -> Group | None:
        box = self.box_of.get(sjh)
        parents = []
        while box:
            parents.append(box)
            box = self._parent.get(box)
        for b in parents:   # 가장 가까운 덩어리부터
            for g in self.groups:
                if g.box == b:
                    return g
        return None

    _parent: dict[str, str] = field(default_factory=dict)


def _kind(f) -> str:
    if f.picker:
        return "달력"
    if f.combo:
        return "펼침목록"
    if f.tag == "select":
        return "목록"
    if f.type == "radio":
        return "라디오"
    if f.type == "checkbox":
        return "체크"
    if f.type in ("password", "file"):
        return {"password": "비밀번호", "file": "파일"}[f.type]
    if f.tag == "textarea":
        return "긴 글칸"
    return "글칸"


def render(frames: list[dict], fields: dict, mask) -> tuple[str, dict[str, str], dict[str, str], dict[str, str], dict[str, str]]:
    """개요(프레임마다 덩어리·칸·단추·글) → 들여 쓴 글. F·B·G 번호는 화면 순서라 같은 모양 화면이면 글이 같다(캐시).
    돌려줌: 글, F번호→sjh, B번호→단추 표시, sjh→G번호, G번호→부모 G번호."""
    lines: list[str] = []
    fmap: dict[str, str] = {}
    bmap: dict[str, str] = {}
    box_of: dict[str, str] = {}
    parent: dict[str, str] = {}
    gno: dict[str, str] = {}
    for fi, fr in enumerate(frames or []):
        items = [i for i in (fr.get("items") or []) if isinstance(i, dict)][:1500]
        par = {b.get("id"): b.get("parent") for b in (fr.get("boxes") or []) if isinstance(b, dict)}
        kids: dict[str | None, list] = {}
        order: list = []
        def place(box):   # 덩어리를 부모 아래에 처음 나온 순서로 둔다
            if box in kids or box is None:
                return
            kids[box] = []
            p = par.get(box)
            place(p)
            kids.setdefault(p, []).append(("box", box))
        kids[None] = []
        for it in items:
            box = it.get("box")
            place(box)
            kids[box].append(("item", it))
        def g_of(box) -> str:
            k = f"{fi}:{box}"
            if k not in gno:
                gno[k] = f"G{len(gno) + 1}"
            return gno[k]
        def emit(box, depth):
            for kind, x in kids.get(box, []):
                pad = "  " * depth
                if kind == "box":
                    if not kids.get(x):
                        continue
                    g = g_of(x)
                    if box is not None:
                        parent[g] = g_of(box)
                    lines.append(f"{pad}[{g}]")
                    emit(x, depth + 1)
                    continue
                t = x.get("t")
                here = g_of(box) if box is not None else ""
                if t == "x":
                    text = mask(str(x.get("text") or ""))[:120]
                    if text:
                        lines.append(f"{pad}글: {text}")
                elif t == "f":
                    f = fields.get(str(x.get("sjh")))
                    if f is None:
                        continue
                    n = f"F{len(fmap) + 1}"
                    fmap[n] = f.sjh
                    box_of[f.sjh] = here
                    bits = [n, _kind(f)]
                    if f.label:
                        bits.append(f"이름표 「{f.label[:80]}」")
                    if f.ph and f.ph != f.label:
                        bits.append(f"안내 「{f.ph[:40]}」")
                    if f.options and (f.tag == "select" or f.type == "radio"):
                        bits.append("보기 " + "|".join(o[:20] for o in f.options[:12]))
                    if f.required:
                        bits.append("필수")
                    if f.off:
                        bits.append("꺼짐")
                    lines.append(pad + " · ".join(bits))
                elif t == "b":
                    n = f"B{len(bmap) + 1}"
                    bmap[n] = str(x.get("id") or "")
                    box_of[bmap[n]] = here
                    lines.append(f"{pad}{n} 단추 「{str(x.get('text') or '')[:30]}」" + (" (꺼짐)" if x.get("off") else ""))
        emit(None, 0)
    return "\n".join(lines), fmap, bmap, box_of, parent


def catalog(conn: sqlite3.Connection) -> tuple[str, str, set[str], dict[str, list[str]]]:
    """기본 정보 키와 이력 묶음·칸 이름(값 없음). 묶음은 늘 보여 주는 것 + 장부에 줄이 있는 것."""
    from app.services.profile import resume
    from app.services.profile.extract import LABELS, SINGLE_KEYS
    items = resume.items(conn)
    secs = [s for s in resume.SECTIONS if s in CORE or items.get(s)]
    cols = {s: resume.cols(s) for s in secs}
    singles = "\n".join(f"{k}: {LABELS[k]}" for k in SINGLE_KEYS)
    sections = "\n".join(f"{s}: " + "·".join(c) for s, c in cols.items())
    return singles, sections, set(SINGLE_KEYS), cols


def _mask_fn(conn: sqlite3.Connection):
    """화면 글 속 내 값(기본 정보 값, 장부 줄의 이름·날짜 …)을 가린다. 4자 이상만(「영어」 같은 흔한 말은 그대로)."""
    from app.services.profile import resume
    vals: set[str] = set()
    for r in conn.execute("SELECT value, confirmed_value FROM profile_fields"):
        vals |= {str(v).strip() for v in (r["value"], r["confirmed_value"]) if v and len(str(v).strip()) >= 2}
    for rows in resume.items(conn).values():
        for row in rows:
            for k, v in row.items():
                if not k.startswith("_") and isinstance(v, str) and len(v.strip()) >= 4:
                    vals.add(v.strip())
    ordered = sorted(vals, key=len, reverse=True)

    def mask(text: str) -> str:
        for v in ordered:
            if v in text:
                text = text.replace(v, "＊" * min(len(v), 6))
        return DATE_RE.sub("0000.00", text)   # 화면에 쌓인 줄의 날짜도 내 값이다
    return mask


@dataclass
class Prep:
    text: str
    fmap: dict[str, str]
    bmap: dict[str, str]
    box_of: dict[str, str]
    parent: dict[str, str]
    by: dict
    shape: str     # 화면 모양 열쇠: 칸·단추·덩어리 줄만(화면 글·쌓인 줄·적은 값은 빼서, 채운 뒤 다시 읽어도 같다)
    suffix: str = ""                                    # 사이트 뒷주소(recruiter.co.kr): 비슷한 지도를 고를 때 같은 솔루션을 먼저
    sigs: list = field(default_factory=list)            # 화면 순서 칸마다 (F번호, 모양): 칸 줄 + 덩어리 제목
    bsigs: list = field(default_factory=list)           # 단추마다 (B번호, 모양)
    members: dict = field(default_factory=dict)         # G번호 → 그 안(아래 덩어리 포함)의 F번호들
    spans: dict = field(default_factory=dict)           # G번호 → (첫 줄, 끝 줄) 개요 글 줄 번호
    owner: dict = field(default_factory=dict)           # F번호 → 바로 감싼 G번호


SHAPES = "apply.formmap."   # 설정: 모양 열쇠 → AI 지도 답(같은 모양이면 다시 안 부름)
INDEX = "apply.formmap_index"   # 설정: 기억한 모양 열쇠 목록(최근 것 뒤, 비슷한 화면 지도 찾기용)
REUSE_MIN = 0.7                 # 새 화면 칸의 이만큼이 옛 지도 칸과 같으면 옛 지도를 이어 쓰고 나머지만 묻는다
KEEP = 60


def _suffix(host: str) -> str:
    parts = [p for p in (host or "").lower().split(".") if p]
    n = 3 if len(parts) >= 3 and parts[-2] in ("co", "or", "go", "ac", "ne", "re", "com") else 2
    return ".".join(parts[-n:])


def _anatomy(text: str):
    """개요 글 → 칸·단추 모양, 덩어리 구성원, 덩어리 줄 범위. 모양 = 칸 줄(번호·꺼짐 뺌) + 가장 가까운 덩어리 제목(짧은 첫 글)."""
    import re
    lines = text.splitlines()
    stack: list[list] = []   # [들여쓰기, G번호, 제목]
    sigs, bsigs, members, spans, owner = [], [], {}, {}, {}
    for i, ln in enumerate(lines):
        ind, t = len(ln) - len(ln.lstrip()), ln.strip()
        while stack and stack[-1][0] >= ind:
            g = stack.pop()
            spans[g[1]] = (spans[g[1]][0], i - 1)
        head = next((b[2] for b in reversed(stack) if b[2]), "")
        if m := re.match(r"\[(G\d+)\]$", t):
            stack.append([ind, m[1], ""])
            spans[m[1]] = (i, len(lines) - 1)
            members.setdefault(m[1], [])
        elif t.startswith("글: "):
            if stack and not stack[-1][2] and len(t) <= 44 and not re.search(r"채용|모집|입사지원서|지원서\s*작성", t):
                stack[-1][2] = t[3:]
        elif m := re.match(r"(F\d+) · (.*)$", t):
            sigs.append((m[1], m[2].replace(" · 꺼짐", "") + " | " + head))
            for b in stack:
                members[b[1]].append(m[1])
            if stack:
                owner[m[1]] = stack[-1][1]
        elif m := re.match(r"(B\d+) 단추 「(.*?)」", t):
            bsigs.append((m[1], m[2] + " | " + head))
    return sigs, bsigs, members, spans, owner


def prepare(conn: sqlite3.Connection, frames: list[dict], fields: list, host: str = "") -> Prep | None:
    if not frames or not fields:
        return None
    import hashlib
    by = {f.sjh: f for f in fields}
    text, fmap, bmap, box_of, parent = render(frames, by, _mask_fn(conn))
    if not fmap:
        return None
    # 화면 글(쌓인 줄 목록 …)과 단추 켜짐·꺼짐은 채우는 동안 바뀌니 모양에서 뺀다
    lines = [ln.strip().replace(" (꺼짐)", "") for ln in text.splitlines() if not ln.strip().startswith("글:")]
    # 사이트 주소는 열쇠에 넣지 않는다: AI 는 개요만 보고 지도를 그리므로, 같은 이력서 솔루션을 쓰는 다른 회사라도
    # 칸·단추·덩어리가 똑같으면 지도도 같다(host 는 예전 호출 모양을 위해 받기만 한다)
    sigs, bsigs, members, spans, owner = _anatomy(text)
    # 같은 「학교명」 칸이라도 고등학교/대학원 제목이 다르면 다른 질문이다.
    # 의미 있는 칸 제목은 포함하되 회사 공고 제목과 입력된 목록 글은 제외한다.
    context = repr((sigs, members, parent))
    shape = hashlib.sha256((FORMMAP_VERSION + "\n" + "\n".join(lines) + context).encode("utf-8")).hexdigest()[:24]
    return Prep(text, fmap, bmap, box_of, parent, by, shape, _suffix(host), sigs, bsigs, members, spans, owner)


def cached(conn: sqlite3.Connection, prep: Prep) -> dict | None:
    from app.db.settings import get_setting
    d = get_setting(conn, SHAPES + prep.shape)
    return d if isinstance(d, dict) else None


def save(conn: sqlite3.Connection, prep: Prep, data: dict) -> dict:
    """지도를 모양 열쇠로 기억한다. 칸·단추 모양과 덩어리 구성원도 같이 두어 다음에 비슷한 화면이 오면 이어 쓴다."""
    from app.db.settings import get_setting, set_setting
    data = {k: v for k, v in data.items() if k != "_reuse"}
    data["_reuse"] = {"suffix": prep.suffix, "sigs": prep.sigs, "bsigs": prep.bsigs,
                      "members": {g: fs for g, fs in prep.members.items() if fs}}
    set_setting(conn, SHAPES + prep.shape, data)
    idx = [k for k in (get_setting(conn, INDEX) or []) if isinstance(k, str) and k != prep.shape]
    set_setting(conn, INDEX, (idx + [prep.shape])[-KEEP:])
    conn.commit()
    return data


def _pair(old: list, new: list) -> dict[str, str]:
    """같은 모양끼리 화면 순서대로 짝(옛 번호 → 새 번호)."""
    from collections import defaultdict
    pool: dict[str, list] = defaultdict(list)
    for n, sig in new:
        pool[sig].append(n)
    out = {}
    for o, sig in old:
        if pool.get(sig):
            out[o] = pool[sig].pop(0)
    return out


def reuse(conn: sqlite3.Connection, prep: Prep) -> dict | None:
    """기억한 지도 중 이 화면과 칸이 가장 많이 같은 것을 이어 쓴다(같은 솔루션을 쓰는 다른 회사, 문항 몇 개만 다름).
    돌려줌: {"data": 새 번호로 옮긴 지도, "todo": 옛 지도에 없는 F번호들} 또는 None(비슷한 게 없음)."""
    from app.db.settings import get_setting
    total = len(prep.sigs)
    if not total:
        return None
    best = None
    for key in reversed(get_setting(conn, INDEX) or []):
        old = get_setting(conn, SHAPES + str(key))
        info = old.get("_reuse") if isinstance(old, dict) else None
        if not isinstance(info, dict):
            continue
        fpair = _pair([tuple(x) for x in info.get("sigs") or []], prep.sigs)
        score = (len(fpair) / total, info.get("suffix") == prep.suffix and bool(prep.suffix))
        if score[0] >= REUSE_MIN and (best is None or score > best[0]):
            best = (score, old, info, fpair)
    if best is None:
        return None
    _, old, info, fpair = best
    bpair = _pair([tuple(x) for x in info.get("bsigs") or []], prep.bsigs)
    fields = {fpair[o]: v for o, v in (old.get("fields") or {}).items() if o in fpair} if isinstance(old.get("fields"), dict) else {}
    groups = []
    for g in old.get("groups") or []:
        if not isinstance(g, dict):
            continue
        moved = [fpair[f] for f in (info.get("members") or {}).get(str(g.get("box")), []) if f in fpair]
        # 옛 덩어리 칸들이 옮겨 간 곳을 모두 품는 가장 작은 새 덩어리
        homes = [b for b, fs in prep.members.items() if moved and set(moved) <= set(fs)]
        if not homes:
            continue
        box = min(homes, key=lambda b: len(prep.members[b]))
        btn = bpair.get(str(g.get("button") or "")) if g.get("button") else None
        if g.get("button") and not btn:
            continue
        gate = fpair.get(str(g.get("gate") or "")) if g.get("gate") else None
        groups.append({**g, "box": box, "button": btn, "gate": gate})
    never = [bpair[b] for b in old.get("never") or [] if isinstance(b, str) and b in bpair]
    todo = [n for n, _ in prep.sigs if n not in set(fpair.values())]
    return {"data": {"fields": fields, "groups": groups, "never": never}, "todo": todo}


def _part(prep: Prep, todo: list[str]) -> str:
    """옛 지도에 없는 칸만 AI 에 보여 줄 작은 개요: 그 칸을 바로 감싼 덩어리(제목·단추 포함)와 바깥 덩어리 머리 줄."""
    lines = prep.text.splitlines()
    todo = set(todo)
    keep: set[int] = set()
    for f in todo:
        g = prep.owner.get(f)
        if not g:
            keep |= {i for i, ln in enumerate(lines) if ln.strip().startswith(f + " · ")}
            continue
        a, b = prep.spans[g]
        keep |= set(range(a, b + 1))
        cur = prep.parent.get(g)
        while cur:   # 바깥 덩어리 머리 줄과 그 바로 아래 글(제목)
            a2 = prep.spans[cur][0]
            keep.add(a2)
            if a2 + 1 < len(lines) and lines[a2 + 1].strip().startswith("글: "):
                keep.add(a2 + 1)
            cur = prep.parent.get(cur)
    # 그 덩어리 안에서도 옛 지도가 이미 아는 칸 줄은 뺀다(덩어리 제목·글·단추와 새 칸만)
    import re
    known = lambda ln: (m := re.match(r"\s*(F\d+) · ", ln)) and m[1] not in todo
    return "\n".join(lines[i] for i in sorted(keep) if not known(lines[i]))


def quick(conn: sqlite3.Connection, prep: Prep) -> dict | None:
    """AI 없이 되는 지도: 기억한 같은 모양, 또는 비슷한 지도를 옮겼더니 남은 칸이 없을 때."""
    data = cached(conn, prep)
    if data is not None:
        return data
    r = reuse(conn, prep)
    return save(conn, prep, r["data"]) if r and not r["todo"] else None


def ask(conn: sqlite3.Connection, prep: Prep, provider=None) -> dict | None:
    """AI 에 지도를 묻고 모양 열쇠로 기억한다. 비슷한 화면 지도가 있으면 그것을 옮기고 새 칸 덩어리만 작게 묻는다.
    AI 가 없거나 실패하면: 옮긴 지도가 있으면 그것(기억은 안 함), 없으면 None."""
    data = quick(conn, prep)
    if data is not None:
        return data
    r = reuse(conn, prep)
    singles, sections, _, _ = catalog(conn)
    outline = _part(prep, r["todo"]) if r else prep.text
    try:
        provider = provider or pick_provider(conn, "forms")
        got = complete_json(conn, provider, "apply_formmap", FORMMAP_VERSION,
                            PROMPT.format(singles=singles, sections=sections, outline=outline))
    except LLMError:
        return r["data"] if r else None
    if not isinstance(got, dict):
        return r["data"] if r else None
    if r:   # 옮긴 지도가 먼저, AI 는 새 칸·새 덩어리만 더한다
        base = r["data"]
        todo = set(r["todo"])
        if isinstance(got.get("fields"), dict):
            base["fields"].update({k: v for k, v in got["fields"].items() if k in todo})
        have = {g["box"] for g in base["groups"]}
        base["groups"] += [g for g in got.get("groups") or [] if isinstance(g, dict) and g.get("box") not in have]
        base["never"] = sorted(set(base["never"]) | {b for b in got.get("never") or [] if isinstance(b, str)})
        got = base
    return save(conn, prep, got)


def can_ask(conn: sqlite3.Connection) -> bool:
    try:
        pick_provider(conn, "forms")
        return True
    except LLMError:
        return False


def build(conn: sqlite3.Connection, frames: list[dict], fields: list, provider=None) -> FormMap | None:
    """화면 개요 + 칸 → 지도(기억한 답이 없으면 그 자리에서 AI). AI 가 없거나 답을 못 읽으면 None(규칙만 쓴다)."""
    prep = prepare(conn, frames, fields)
    if prep is None:
        return None
    data = quick(conn, prep) or ask(conn, prep, provider)
    return interpret(conn, prep, data) if data else None


def interpret(conn: sqlite3.Connection, prep: Prep, data: dict) -> FormMap | None:
    """AI 답(F·B·G 번호) → 이번에 읽은 칸 표시(sjh)·단추 표시로. 단추·구분 칸이 덩어리 밖이면 버린다."""
    if not isinstance(data, dict):
        return None
    fmap, bmap, box_of, parent, by = prep.fmap, prep.bmap, prep.box_of, prep.parent, prep.by
    _, _, single_keys, cols = catalog(conn)
    out = FormMap(box_of=box_of)
    out._parent = parent
    button_text = {n: sig.split(" | ", 1)[0] for n, sig in prep.bsigs}
    never = {n for n, text in button_text.items() if NEVER_BTN_RE.search(text)}
    never.update(x for x in data.get("never") or [] if isinstance(x, str))
    for n, v in (data.get("fields") or {}).items() if isinstance(data.get("fields"), dict) else []:
        sjh = fmap.get(str(n).strip())
        if not sjh:
            continue
        out.fields[sjh] = _key(v, single_keys, cols)
    gsjh = {v: k for k, v in fmap.items()}
    for g in data.get("groups") or []:
        if not isinstance(g, dict):
            continue
        box = str(g.get("box") or "")
        ledger = [s for s in (g.get("ledger") or []) if isinstance(s, str) and s in cols]
        if not box or not ledger:
            continue
        rep = g.get("repeat") if g.get("repeat") in REPEATS else "none"
        btn = bmap.get(str(g.get("button") or ""))
        gate = fmap.get(str(g.get("gate") or ""))
        # AI 가 이름표 덩어리처럼 한 단계 안쪽을 짚었으면, 짚은 단추·구분 칸을 둘 다 품는 바깥 덩어리로 넓힌다
        while parent.get(box) and any(x and not _within(box_of.get(x, ""), box, parent) for x in (btn, gate)):
            box = parent[box]
        inside = lambda node, box=box: _within(node, box, parent)
        # 단추는 그 덩어리 안, 줄 쌓기 꼴 글, 제출·다음·임시 저장 꼴이 아닌 것만(AI 가 잘못 짚어도 안 누른다)
        if btn and not (inside(box_of.get(btn, "")) and str(g.get("button")) not in never
                        and ROW_BTN_RE.search(button_text.get(str(g.get("button")), ""))):
            btn = None
        if gate and not (inside(box_of.get(gate, "")) and (by[gate].combo or by[gate].tag == "select")):
            gate = None
        words = {}
        gw = g.get("gate_words") if isinstance(g.get("gate_words"), dict) else {}
        for s in ledger:
            w = gw.get(s)
            words[s] = [x for x in ([w] if isinstance(w, str) else w if isinstance(w, list) else []) if isinstance(x, str) and x] + [s]
        members = [s for s, b in box_of.items() if s in by and inside(b)]
        if rep == "entry_save" and btn and not gate:
            # 구분 칸을 안 짚었어도 덩어리 안 칸이 펼침 목록·목록 하나뿐이면(학력 구분을 골라야 학교 칸이 나옴) 그게 구분 칸이다.
            # 칸이 여럿 보이면 구분 없이 「채우고 저장」을 되풀이하는 꼴(경력사항)
            solo = [s for s in members if by[s].kind != "skip"]
            if len(solo) == 1 and (by[solo[0]].combo or by[solo[0]].tag == "select"):
                gate = solo[0]
        if rep == "entry_save" and not btn:
            rep = "none"
        if rep == "add_button" and not btn:
            rep = "none"
        out.groups.append(Group(box=box, ledger=ledger, repeat=rep, button=btn, gate=gate, gate_words=words, fields=members))
    out.never = {bmap[b] for b in never if b in bmap}
    return out


def _within(node: str, box: str, parent: dict[str, str]) -> bool:
    while node:
        if node == box:
            return True
        node = parent.get(node, "")
    return False


def _key(v, single_keys: set[str], cols: dict[str, list[str]]):
    if not isinstance(v, str) or not v.strip():
        return None
    v = v.strip()
    if v in single_keys:
        return v
    if "." in v:
        sec, col = v.split(".", 1)
        if sec in cols and col in cols[sec]:
            return (sec, col)
    return None


def entry_columns(conn: sqlite3.Connection, sec: str, labels: list[str], provider=None) -> dict[int, str]:
    """줄 적기 덩어리에서 구분을 고른 뒤 나온 칸 이름표 → 장부 칸(규칙으로 못 맞춘 것만, AI 1번·캐시)."""
    from app.services.profile import resume
    if not labels:
        return {}
    cols = resume.cols(sec)
    try:
        provider = provider or pick_provider(conn, "forms")
        data = complete_json(conn, provider, "apply_formmap_cols", FORMMAP_VERSION,
                             COLS_PROMPT.format(sec=sec, cols="·".join(cols),
                                                labels="\n".join(f"{i}: {l}" for i, l in enumerate(labels, 1))))
    except LLMError:
        return {}
    out = {}
    for k, v in (data or {}).items() if isinstance(data, dict) else []:
        try:
            i = int(str(k).strip()) - 1
        except ValueError:
            continue
        if 0 <= i < len(labels) and isinstance(v, str) and v in cols:
            out[i] = v
    return out


PICK_PROMPT = """채용 지원서의 「구분」 목록에서 지원자 장부 「{sec}」 한 줄에 맞는 보기 하나를 골라 줘.
장부 줄의 구분 값(이름·날짜 같은 값은 없음): {facts}
보기: {options}
JSON 하나만: {{"pick": "보기 글 그대로"}} (맞는 게 없으면 null)"""
# 구분을 고르는 데 쓰는 칸(이름·날짜·기관처럼 사람을 알아볼 수 있는 값은 안 보낸다)
FACT_COLS = re.compile(r"학위|구분|종류|유형|과정|수업\s*연한|학제|졸업\s*여부|졸업\s*상태|등급|분류")


def pick_gate(conn: sqlite3.Connection, sec: str, n: int, options: list[str], provider=None) -> str | None:
    """구분 보기 중 장부 sec n 번째 줄에 맞는 것(「대학교(2,3년)」·「대학교(4년)」처럼 묶음 이름이 든 보기가 여럿일 때).
    줄의 구분 성격 칸만 AI 에 보낸다. AI 가 없으면 None(직접 고르게)."""
    from app.services.profile import resume
    rows = resume.rows_of(resume.items(conn), sec)
    if not options or not 1 <= n <= len(rows):
        return None
    row = rows[n - 1]
    facts = {c: v for c, v in row.items() if not c.startswith("_") and isinstance(v, str) and v and FACT_COLS.search(c) and len(v) <= 20}
    try:
        provider = provider or pick_provider(conn, "forms")
        data = complete_json(conn, provider, "apply_formmap_gate", FORMMAP_VERSION,
                             PICK_PROMPT.format(sec=sec, facts=", ".join(f"{c}: {v}" for c, v in facts.items()) or "(없음)",
                                                options=" | ".join(options[:30])))
    except LLMError:
        return None
    got = data.get("pick") if isinstance(data, dict) else None
    return got if isinstance(got, str) and got in options else None
