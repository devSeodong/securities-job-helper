"""F-12·F-13 모의 심사. 네 단계로 진행하고, 모든 단계를 review_events 에 남긴다.

1. 혼자 읽기: 15석이 각자 답을 읽고 고칠 곳을 최대 3개 낸다(여러 개를 함께 부른다).
   앞부분(공고·문항·답·경험 카드)은 15석이 똑같고 역할 지시만 맨 뒤에 붙는다.
2. 묶기: 같은 구절(또는 한쪽이 다른 쪽을 품는 구절)을 짚은 지적을 하나로 묶는다. AI 호출 없음.
3. 반박: 지적마다 낸 사람과 다른 모델의 심사위원 2명이 답·카드에서 근거를 찾아 반박하거나 동의한다.
   한 사람에게 맡은 지적을 한 번에 보내서 호출은 많아야 15번.
4. 판정: 근거 구절을 단 반박이 있으면 풀림, 근거 없는 반박·일부 반박이면 일부, 없으면 남김(AI 호출 없음).
   남은 지적만 AI 1번으로 고친 문장을 받는다. 카드에 없는 사실이 필요하면 지어내지 않고 질문으로 만든다.

실시간 화면은 review_events 를 다시 틀 뿐이라, 앱을 다시 켜도 지난 심사를 처음부터 볼 수 있다.
같은 답·같은 자리 배치면 지난 심사를 다시 보여 주고, AI 답도 llm_cache 에서 다시 쓴다.
"""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import threading
import time
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from datetime import datetime

from app.db.settings import get_setting
from app.services.llm.client import _record, cache_key, extract_json
from app.services.llm import usage
from app.services.llm.providers import PROVIDERS, LLMError, Provider
from app.services.postings.essays import plain
from app.services.review.seats import MODELS, Seat, allocate_seats, clamp, rebuttal_candidates, seat_counts

VERSION = "panel-v5"   # v5: 고친 문장은 원래 구절을 살려 짚은 곳만, v4: 회사 분석(SWOT) 몇 줄, v2: 고친 문장 글자 수 제한, v3: 증권사 고정 빼고 공고 직무 기준·초점과 나열을 보고 문단째 줄이기
MAX_PREFIX_CHARS = 5_000   # 공통 앞부분. 역할 지시를 붙여도 한 번에 약 4,000토큰 이하
MAX_REBUT_ISSUES = 10      # 반박에 올리는 지적 수(자리 많이 받은 순)
DEFAULT_WORKERS = 3        # 구독 한도를 생각해 동시에 부르는 수

MODEL_LABEL = {"gpt": "GPT", "claude": "Claude", "gemini": "Gemini"}
# 피그마 T-05a 이름표와 맞춘다
ROLE_LABEL = {"hr": "채용 담당", "peer": "직무 실무", "team_lead": "팀 리더", "risk": "성과 검증", "executive": "압박 면접"}
ROLE_INITIAL = {"hr": "채", "peer": "실", "team_lead": "리", "risk": "성", "executive": "압"}
ROLE_FOCUS = {
    "hr": "이 회사의 채용 담당자야. 문항이 묻는 것에 한 가지 답을 했는지, 경험과 사실을 나열하지 않고 하나의 메시지로 모았는지, "
          "구성이 읽기 쉬운지, 회사가 찾는 사람과 이어지는지 본다.",
    "peer": "이 공고 직무의 실무자야. 실제 업무와 맞는지, 무엇을 했는지 행동이 구체적인지, 직무와 상관없는 사실로 분량을 채우지 않았는지 본다.",
    "team_lead": "이 공고 직무의 팀 리더야. 이 사람에게 바로 일을 맡길 수 있는지, 판단의 이유가 보이는지, 글이 한 장면을 깊게 보여 주는지 본다.",
    "risk": "성과 검증 담당이야. 부풀린 말, 경험 카드와 다른 말, 근거 없는 숫자와 성과를 본다.",
    "executive": "압박 면접관이야. 면접에서 파고들면 무너질 문장, 이유가 빠진 판단을 찾는다.",
}
SEVERITY = ("high", "mid", "low")
ROUND_LABEL = {1: "각자 읽기", 2: "쟁점 묶기", 3: "서로 반박", 4: "판정"}
ROUND_TIP = {1: "심사위원마다 다른 사람 의견을 보지 않고 답을 혼자 읽고, 자기 역할에서 고칠 곳을 3개까지 내요.",
             2: "같은 구절을 짚은 지적끼리 하나로 묶어요. AI는 부르지 않아요.",
             3: "다른 AI 심사위원 2명이 그 지적이 맞는지 반박해요.",
             4: "근거를 단 반박이 이기면 그 지적은 풀리고, 남은 지적만 고친 문장을 받아요."}
STATUS_LABEL = {"kept": "남김", "partly": "일부 맞음", "resolved": "반박으로 풀림"}

_ACTIVE: dict[int, threading.Thread] = {}
# 실시간 화면의 스트리밍: 심사 id → {자리 번호(고친 문장은 0): 지금까지 나온 읽을 수 있는 글}.
# 글자 조각은 DB 에 쌓지 않는다(끝난 말만 review_events 에 남고, 다시 보기는 그걸 튼다).
LIVE: dict[int, dict[int, str]] = {}
_FIELD_RE = re.compile(r'"(title|reason|text|fix|problem)"\s*:\s*"((?:[^"\\]|\\.)*)', re.S)


def readable(buf: str) -> str:
    """AI 가 JSON 으로 쓰는 중인 글에서 사람이 읽을 부분(제목·이유·반박)만 꺼낸다. 덜 쓴 문자열도 보여 준다."""
    out = []
    for m in _FIELD_RE.finditer(buf):
        raw = m.group(2).rstrip("\\")
        try:
            v = json.loads(f'"{raw}"')
        except json.JSONDecodeError:
            v = raw
        if v and v not in ("null", "None"):
            out.append(v if m.group(1) != "title" else f"[{v}]")
    return " ".join(out)


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def connected(conn: sqlite3.Connection) -> dict[str, Provider]:
    """연결된 모델만(GPT 는 Codex CLI 에 ChatGPT 계정으로 로그인했을 때)."""
    out = {}
    for name, cls in PROVIDERS.items():
        p = cls(get_setting(conn, f"llm.model.{name}", "") or "")
        ok, _why = p.available()
        if ok:
            out[name] = p
    return out


# ---------------------------------------------------------------- 프롬프트

def _answer(conn, pid: int, qid: int):
    a = conn.execute("""SELECT a.* FROM essay_answers a JOIN essay_questions q ON q.id = a.essay_question_id
                        WHERE a.essay_question_id = ? AND q.posting_id = ? ORDER BY a.version DESC LIMIT 1""",
                     (qid, pid)).fetchone()
    if a is None:
        raise ValueError("심사할 답이 없어요. 먼저 답을 쓰고 저장해 주세요.")
    return a


def _cards(conn, answer) -> list[str]:
    out = []
    for i in json.loads(answer["experience_ids_json"] or "[]")[:3]:
        e = conn.execute("SELECT id, title, card_text FROM experiences WHERE id = ?", (i,)).fetchone()
        if e:
            out.append(f"E{e['id']} {e['title']}: {(e['card_text'] or '').replace(chr(10), ' / ')}")
    return out


def _limit(conn, answer) -> int | None:
    r = conn.execute("SELECT char_limit FROM essay_questions WHERE id = ?", (answer["essay_question_id"],)).fetchone()
    return r[0] if r else None


def shared_prefix(conn, answer) -> str:
    """15석이 똑같이 받는 앞부분. 연락처·주소는 경험 카드에 애초에 없다(가린 글로 만든 카드)."""
    q = conn.execute("SELECT * FROM essay_questions WHERE id = ?", (answer["essay_question_id"],)).fetchone()
    p = conn.execute("SELECT * FROM postings WHERE id = ?", (q["posting_id"],)).fetchone()
    from app.services.postings import card as card_mod
    card = card_mod.load(conn, p["id"])
    from app.services.postings import rules
    head = ["아래는 지원자의 자기소개서 답 하나와, 그 사람의 경험 카드야. 아래 공고의 회사·직무 기준으로 읽어.",
            *rules.reviewer_block(rules.get_rules(conn, p["id"])), "",
            f"공고: {p['company'] or '미정'} / 직무: {p['job_family'] or '미정'}"]
    for k, label in (("duties", "하는 일"), ("keywords", "핵심 낱말")):
        if card.get(k):
            head.append(f"{label}: " + ", ".join(card[k][:6]))
    from app.services.company import report, swot
    head += swot.essay_lines(conn, p["company"], q, limit=1500)   # 검토는 전송량을 지키려고 짧게
    head += report.essay_lines(conn, p["company"], q, limit=800)
    head += ["", f"문항: {q['text']}" + (f" ({q['char_limit']}자 이내)" if q["char_limit"] else ""), "",
             "답:", answer["text"], "", "경험 카드:"]
    cards = _cards(conn, answer)
    room = MAX_PREFIX_CHARS - sum(len(x) + 1 for x in head)
    if cards:
        per = max(120, room // len(cards) - 4)
        cards = [x[:per] for x in cards]
    return "\n".join(head + (cards or ["(연결한 경험 없음)"]))


def solo_prompt(prefix: str, seat: Seat) -> str:
    return prefix + f"""

---
너는 서류 심사위원 {seat.no}번이고, {ROLE_FOCUS[seat.role]}
위 답을 혼자 읽고, 네 역할에서 가장 중요한 고칠 곳을 많아야 3개 골라.
- quote 는 답에서 그대로 옮긴 구절(바꾸지 말 것).
- 근거 없이 트집 잡지 마. 고칠 곳이 없으면 빈 배열.
- 문장 하나보다 글 전체의 문제가 더 크면 그걸 먼저 짚어: 이력서처럼 사실을 늘어놓은 문단, 문항·직무와 상관없는 문단,
  메시지가 여럿으로 흩어진 글. 이때 quote 는 그 문단 전체를 그대로 옮긴다.
- 고치려면 경험 카드에 없는 사실이 필요하면 need_info 에 지원자에게 물을 질문 하나.
JSON 하나만 답해:
{{"issues": [{{"title": "짧은 제목", "quote": "...", "severity": "high|mid|low", "reason": "왜 문제인지 한두 문장", "need_info": null}}]}}"""


def rebut_prompt(prefix: str, seat: Seat, issues: list[dict]) -> str:
    lines = [f"#{i['n']} 「{i['quote'] or '(답 전체)'}」 {i['title']}: {i['detail']}" for i in issues]
    return prefix + f"""

---
너는 서류 심사위원 {seat.no}번이고, {ROLE_FOCUS[seat.role]}
다른 심사위원들이 아래 지적을 냈어. 하나씩 다시 봐.
- 답이나 경험 카드에 그 지적을 뒤집을 근거가 있으면 rebut, 일부만 맞으면 partly, 근거가 없으면 agree.
- rebut·partly 면 근거가 되는 구절을 답이나 경험 카드에서 그대로 옮겨 quote 에 넣어.
지적:
{chr(10).join(lines)}
JSON 하나만 답해:
{{"answers": [{{"issue": 번호, "stance": "agree|rebut|partly", "quote": "근거 구절 또는 빈 문자열", "text": "한두 문장"}}]}}"""


def length_rule(text: str, limit: int | None) -> str:
    """고친 문장을 모두 넣어도 글자 수 제한(공백 포함)을 넘지 않게 하는 한 줄. 제한이 없으면 빈 문자열."""
    if not limit:
        return ""
    room = limit - len(text)
    if room > 0:
        return (f"- 글자 수 제한은 공백 포함 {limit}자이고 지금 답은 {len(text)}자야. 고친 문장을 모두 넣어도 {limit}자를 넘지 않게, "
                f"고친 문장들이 원래 구절보다 늘어나는 글자는 모두 합쳐 {room}자 안으로.")
    return (f"- 글자 수 제한은 공백 포함 {limit}자인데 지금 답은 {len(text)}자로 이미 {-room}자 넘쳐. "
            f"고친 문장은 원래 구절보다 짧게 써서 모두 합쳐 {-room}자 이상 줄여.")


# 고친 문장은 원래 구절을 손보는 것: 짚지 않은 사실까지 빼고 새로 쓰면 글이 오히려 어색해진다(빠른 검토도 같이 씀)
KEEP_RULE = """- 고친 문장은 원래 구절을 손보는 것이지 새로 쓰는 게 아니야. 지적이 짚은 곳만 바꾸고, 지적과 상관없는 원래 구절의 사실·흐름(무엇을 했고, 그 결과 누가 무엇을 했는지)은 그대로 살려.
- 문장 하나를 짚었으면 고친 문장도 그 문장 하나를 대신하는 비슷한 길이(많아야 1.5배)로 써. 앞뒤 문장과 이어 읽어도 자연스러워야 해.
- 원래 구절에 있던 내용을 빼는 건 지적이 그 내용을 빼라고 할 때(나열·초점·사실과 다름)만."""


def fix_prompt(prefix: str, issues: list[dict], length: str = "", facts: str = "") -> str:
    lines = [f"#{i['n']} 「{i['quote'] or '(답 전체)'}」 {i['title']}: {i['detail']}" for i in issues]
    if facts:   # 결과 화면에서 지원자가 이 지적에 답한 사실. 원래 구절을 갈아 끼우지 않고 그 안에 더한다
        lines.append(f"지원자가 이 지적에 새로 알려 준 사실(근거로 써도 돼. 원래 구절을 이 사실로 바꿔 쓰지 말고, "
                     f"원래 구절의 내용은 살린 채 막연했던 곳을 이 사실로 구체적으로 채워): {facts}")
    return prefix + f"""

---
심사위원 여러 명이 읽고 남긴 지적이야. 지적마다 답의 그 구절을 고친 문장을 제안해.
- 경험 카드와 답에 있는 사실로만 고쳐. 숫자·성과·역할을 지어내지 마.{chr(10) + length if length else ""}
{KEEP_RULE}
- 문단 전체를 짚은 지적이면 fix 는 그 문단을 대신할 글이야: 나열을 덜어 글의 메시지를 받치는 사실만 남기고 짧게 줄인다.
- fix 는 지원서에 그대로 붙여 넣는 문장이라 마크다운 기호(**, -, #)를 쓰지 않는다.
- 고치려면 카드에 없는 사실이 필요하면 fix 는 null, need_info 에 지원자에게 물을 질문 하나.
- interview: 이 답을 읽은 면접관이 물을 꼬리 질문 3개.
지적:
{chr(10).join(lines)}
JSON 하나만 답해:
{{"fixes": [{{"issue": 번호, "fix": "고친 문장 또는 null", "need_info": null}}], "interview": ["..."]}}"""


# ---------------------------------------------------------------- 시작·멈춤

def _config(seats: list[Seat], providers: dict[str, Provider]) -> str:
    return json.dumps([(s.no, s.role, s.model, providers[s.model].model) for s in seats])


def max_calls(n_seats: int) -> int:
    """한 번 심사에 드는 AI 호출 수의 많아야 값: 각자 읽기 + 반박(사람당 1번) + 고친 문장 1번."""
    return n_seats + n_seats + 1


def _reusable(conn, a, h):
    old = conn.execute("SELECT id, status FROM reviews WHERE essay_answer_id = ? AND mode = 'panel15' AND input_hash = ? "
                       "AND status != 'failed' ORDER BY id DESC LIMIT 1", (a["id"], h)).fetchone()
    if old:
        alive = _ACTIVE.get(old["id"])
        if old["status"] == "done" or (alive and alive.is_alive()):
            return old["id"], True
        return old["id"], False
    return None, False


SIZE = "panel.size"   # 심사위원 수(2~15), 마지막으로 고른 값


def size_of(conn) -> int:
    return clamp(get_setting(conn, SIZE) or 15)


def preview(conn: sqlite3.Connection, pid: int, qid: int, providers: dict[str, Provider], size: int | None = None) -> dict | None:
    """F-19 보내기 전 미리 보기. 지난 심사를 다시 보여 줄 거면 None(AI 를 안 부르니까)."""
    a = _answer(conn, pid, qid)
    seats = allocate_seats([m for m in MODELS if m in providers], size or size_of(conn))
    prefix = shared_prefix(conn, a)
    h = hashlib.sha256((VERSION + prefix + _config(seats, providers)).encode("utf-8")).hexdigest()
    if _reusable(conn, a, h)[1]:
        return None
    m = usage.month(conn)
    return {"seats": seat_counts(seats) if seats else {}, "n_seats": len(seats), "max_calls": max_calls(len(seats)),
            "prefix": prefix, "tokens": round(len(prefix) / usage.CHARS_PER_TOKEN), "month": m,
            "blanks": a["text"].count("［빈 자리"),
            "models": [MODEL_LABEL.get(k, k) for k in MODELS if k in providers]}


def start(conn: sqlite3.Connection, pid: int, qid: int, providers: dict[str, Provider], size: int | None = None) -> dict:
    """심사 한 건을 만든다(진행은 run). 같은 답·같은 자리(사람 수 포함)면 지난 심사를 돌려준다."""
    a = _answer(conn, pid, qid)
    seats = allocate_seats([m for m in MODELS if m in providers], size or size_of(conn))
    config = _config(seats, providers)
    h = hashlib.sha256((VERSION + shared_prefix(conn, a) + config).encode("utf-8")).hexdigest()
    old_id, reuse_old = _reusable(conn, a, h)
    if reuse_old:
        return {"id": old_id, "new": False}
    usage.check(conn, max_calls(len(seats)), panel=True)
    old = {"id": old_id} if old_id else None
    if old:
        conn.execute("UPDATE reviews SET status = 'failed', error = ?, finished_at = ? WHERE id = ?",
                     ("앱이 꺼지면서 심사가 멈췄어요.", _now(), old["id"]))
    rid = conn.execute("INSERT INTO reviews(essay_answer_id, mode, config_hash, input_hash, status, model) "
                       "VALUES (?, 'panel15', ?, ?, 'queued', ?)",
                       (a["id"], config, h, ",".join(sorted(providers)))).lastrowid
    conn.execute("UPDATE postings SET status = 'reviewing' WHERE id = ? AND status IN ('new', 'interest', 'writing')", (pid,))
    conn.commit()
    return {"id": rid, "new": True}


def start_background(db_path, rid: int, providers: dict[str, Provider]) -> threading.Thread:
    """화면을 막지 않게 따로 돈다. SQLite 연결은 스레드마다 따로 연다."""
    def go():
        from app.db import connect
        c = connect(db_path)
        try:
            run(c, rid, providers)
        except Exception:      # run 이 실패를 기록한다. 스레드 밖으로는 내보내지 않는다
            pass
        finally:
            c.close()
            _ACTIVE.pop(rid, None)
    t = threading.Thread(target=go, name=f"panel-{rid}", daemon=True)
    _ACTIVE[rid] = t
    t.start()
    return t


def set_paused(conn: sqlite3.Connection, rid: int, paused: bool) -> None:
    if paused:
        conn.execute("UPDATE reviews SET status = 'paused' WHERE id = ? AND status IN ('queued', 'running')", (rid,))
    else:
        conn.execute("UPDATE reviews SET status = 'running' WHERE id = ? AND status = 'paused'", (rid,))
    conn.commit()


def _wait_if_paused(conn, rid: int) -> None:
    while conn.execute("SELECT status FROM reviews WHERE id = ?", (rid,)).fetchone()[0] == "paused":
        time.sleep(0.3)


# ---------------------------------------------------------------- 진행

class _Run:
    def __init__(self, conn, rid, providers, workers):
        self.conn, self.rid, self.providers, self.workers = conn, rid, providers, workers
        self.calls = 0
        self.reuse = usage.reuse(conn)
        self.round = 1
        self.seq = conn.execute("SELECT COALESCE(MAX(seq), 0) FROM review_events WHERE review_id = ?", (rid,)).fetchone()[0]

    def emit(self, rnd: int, kind: str, text: str, seat: Seat | None = None, issue_id=None, quote=None, stance=None):
        self.seq += 1
        self.conn.execute(
            "INSERT INTO review_events(review_id, seq, round, model, role, seat, kind, issue_id, text, quote, stance, created_at)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            (self.rid, self.seq, rnd, seat.model if seat else None, seat.role if seat else None, seat.no if seat else None,
             kind, issue_id, text, quote, stance, _now()))
        self.conn.commit()

    def _sink(self, slot: int):
        live = LIVE.setdefault(self.rid, {})

        def on_text(buf: str):
            text = readable(buf)
            if text:
                live[slot] = text
        return on_text

    def ask_all(self, jobs):
        """jobs = [(tag, provider, prompt)]. 끝나는 대로 (tag, data, error). DB 는 이 스레드에서만 만진다."""
        pending, inflight = list(jobs), {}
        with ThreadPoolExecutor(max_workers=self.workers) as ex:
            while pending or inflight:
                while pending and len(inflight) < self.workers:
                    _wait_if_paused(self.conn, self.rid)
                    tag, p, prompt = pending.pop(0)
                    key = cache_key(p, VERSION, prompt)
                    row = self.conn.execute("SELECT response_json FROM llm_cache WHERE cache_key = ?", (key,)).fetchone() \
                        if self.reuse else None
                    if row:
                        yield tag, json.loads(row[0]), None
                        continue
                    if isinstance(tag, Seat):    # 실시간 화면의 「쓰는 중」
                        self.emit(self.round, "typing", "쓰고 있어요", tag)
                    slot = tag.no if isinstance(tag, Seat) else 0
                    inflight[ex.submit(_call, p, prompt, self._sink(slot))] = (tag, p, key)
                if not inflight:
                    continue
                done, _ = wait(inflight, return_when=FIRST_COMPLETED)
                for f in done:
                    tag, p, key = inflight.pop(f)
                    LIVE.get(self.rid, {}).pop(tag.no if isinstance(tag, Seat) else 0, None)
                    try:
                        replies, data = f.result()
                    except LLMError as e:
                        yield tag, None, str(e)
                        continue
                    for r in replies:
                        _record(self.conn, "review_panel", p, r, key)
                    self.calls += len(replies)
                    self.conn.execute("UPDATE reviews SET result_json = ? WHERE id = ?",
                                      (json.dumps({"calls": self.calls}), self.rid))
                    self.conn.execute("INSERT OR REPLACE INTO llm_cache(cache_key, response_json) VALUES (?, ?)",
                                      (key, json.dumps(data, ensure_ascii=False)))
                    self.conn.commit()
                    yield tag, data, None


def _call(p: Provider, prompt: str, on_text=None):
    stream = getattr(p, "run_stream", None)
    replies = [stream(prompt, on_text) if stream and on_text else p.run(prompt)]
    try:
        return replies, extract_json(replies[0].text)
    except ValueError:
        replies.append(p.run(prompt + "\n\n앞의 답이 JSON 형식이 아니었어요. 설명 없이 JSON 하나만 다시 보내 주세요."))
        try:
            return replies, extract_json(replies[1].text)
        except ValueError as e:
            raise LLMError("AI 답을 읽지 못했어요.") from e


def _seat_name(s: Seat) -> str:
    return f"{s.no}번 {ROLE_LABEL[s.role]}({MODEL_LABEL[s.model]})"


def _s(v) -> str:
    v = "" if v is None else str(v).strip()
    return "" if v in ("null", "None") else v


def run(conn: sqlite3.Connection, rid: int, providers: dict[str, Provider], workers: int | None = None) -> None:
    rv = conn.execute("SELECT * FROM reviews WHERE id = ?", (rid,)).fetchone()
    a = conn.execute("SELECT * FROM essay_answers WHERE id = ?", (rv["essay_answer_id"],)).fetchone()
    q = conn.execute("SELECT * FROM essay_questions WHERE id = ?", (a["essay_question_id"],)).fetchone()
    workers = workers or int(get_setting(conn, "review.parallel", "") or DEFAULT_WORKERS)
    r = _Run(conn, rid, providers, max(1, workers))
    conn.execute("UPDATE reviews SET status = 'running', started_at = ? WHERE id = ? AND status = 'queued'", (_now(), rid))
    conn.commit()
    try:
        _rounds(conn, r, a, q, providers)
        LIVE.pop(rid, None)
    except Exception as e:
        LIVE.pop(rid, None)
        msg = str(e) if isinstance(e, (LLMError, ValueError)) else "심사 중에 문제가 생겼어요. 다시 시도해 주세요."
        conn.execute("UPDATE reviews SET status = 'failed', error = ?, finished_at = ? WHERE id = ?", (msg, _now(), rid))
        conn.commit()
        r.emit(4, "system", f"심사를 멈췄어요. {msg}")
        raise


def _seats_of(conn, rid: int, providers) -> list[Seat]:
    """심사를 만들 때 정한 자리(사람 수 포함). 예전 기록엔 없으면 15석."""
    row = conn.execute("SELECT config_hash FROM reviews WHERE id = ?", (rid,)).fetchone()
    try:
        seats = [Seat(no=c[0], role=c[1], model=c[2]) for c in json.loads(row[0])]
        if seats and all(s.model in providers for s in seats):
            return seats
    except (TypeError, ValueError, IndexError, KeyError):
        pass
    return allocate_seats([m for m in MODELS if m in providers])


def _rounds(conn, r: _Run, a, q, providers) -> None:
    from app.services.postings.draft import _add_gap

    seats = _seats_of(conn, r.rid, providers)
    by_no = {s.no: s for s in seats}
    prefix = shared_prefix(conn, a)
    evidence = a["text"] + "\n" + "\n".join(_cards(conn, a))
    counts = " · ".join(f"{MODEL_LABEL[m]} {n}명" for m, n in seat_counts(seats).items())

    # 1. 혼자 읽기 ----------------------------------------------------
    r.emit(1, "system", f"심사위원 {len(seats)}명이 각자 답을 읽고 있어요. ({counts})")
    raised: list[tuple[Seat, dict]] = []
    answered, clean = 0, 0
    for seat, data, err in r.ask_all([(s, providers[s.model], solo_prompt(prefix, s)) for s in seats]):
        if err:
            r.emit(1, "system", f"{_seat_name(seat)} 답을 받지 못했어요. {err}", seat)
            continue
        answered += 1
        items = [it for it in (data.get("issues") if isinstance(data, dict) else None) or [] if isinstance(it, dict)]
        mine = 0
        for it in items[:3]:
            title, reason = _s(it.get("title")), _s(it.get("reason"))
            if not (title or reason):
                continue
            quote = _s(it.get("quote"))
            if quote and quote not in a["text"]:
                quote = ""             # 답에 없는 인용(바꿔 옮긴 것)은 버리고 지적만 둔다
            it = {"title": title or reason[:20], "reason": reason, "quote": quote,
                  "severity": it.get("severity") if it.get("severity") in SEVERITY else "mid",
                  "need_info": _s(it.get("need_info"))}
            raised.append((seat, it))
            mine += 1
            r.emit(1, "raise", f"{it['title']} · {reason}" if reason else it["title"], seat, quote=quote or None)
        if not mine:
            clean += 1
            r.emit(1, "system", "고칠 곳을 찾지 못했어요.", seat)
    if answered == 0:
        raise LLMError("심사위원 답을 하나도 받지 못했어요. 설정에서 AI 연결을 확인해 주세요.")

    r.round = 2
    # 2. 묶기 ------------------------------------------------------------
    raised.sort(key=lambda x: x[0].no)   # 답이 온 순서와 상관없이 같은 결과가 나오게(캐시가 맞도록)
    groups: list[dict] = []
    for seat, it in raised:
        g = next((g for g in groups if _same(g, it)), None)
        if g is None:
            g = {"title": it["title"], "quote": it["quote"], "severity": it["severity"], "reasons": [],
                 "seats": [], "need": []}
            groups.append(g)
        if it["quote"] and (not g["quote"] or len(it["quote"]) < len(g["quote"])):
            g["quote"] = it["quote"]   # 겹치면 짧은 쪽(더 정확히 짚은 구절)
        if SEVERITY.index(it["severity"]) < SEVERITY.index(g["severity"]):
            g["severity"] = it["severity"]
        if it["reason"] and it["reason"] not in g["reasons"]:
            g["reasons"].append(it["reason"])
        if seat.no not in g["seats"]:
            g["seats"].append(seat.no)
        if it["need_info"] and it["need_info"] not in g["need"]:
            g["need"].append(it["need_info"])
    groups.sort(key=lambda g: (-len(g["seats"]), SEVERITY.index(g["severity"]), g["seats"][0]))
    issues = []
    for n, g in enumerate(groups, 1):
        iid = conn.execute(
            "INSERT INTO review_issues(review_id, no, title, severity, kind, detail, quote, suggestion_before, raised_by_json, need_info)"
            " VALUES (?,?,?,?,?,?,?,?,?,?)",
            (r.rid, n, g["title"], g["severity"], "panel", " / ".join(g["reasons"][:3]), g["quote"] or None,
             g["quote"] or None, json.dumps(g["seats"]), g["need"][0] if g["need"] else None)).lastrowid
        issues.append({"id": iid, "n": n, "title": g["title"], "quote": g["quote"], "detail": " / ".join(g["reasons"][:3]),
                       "seats": g["seats"], "need": g["need"], "rebuts": []})
    conn.commit()
    r.emit(2, "system", f"지적 {len(raised)}개를 같은 곳끼리 묶어 {len(issues)}개로 정리했어요."
           + (f" 심사위원 {clean}명은 고칠 곳이 없다고 봤어요." if clean else ""))

    for i in issues:   # 실시간 화면의 「쟁점 판세」가 이 줄로 쟁점을 만든다
        r.emit(2, "system", f"쟁점 {i['n']} 「{i['title']}」: {len(i['seats'])}명이 짚었어요.", issue_id=i["id"],
               quote=i["quote"] or None)
    r.round = 3
    # 3. 반박 ------------------------------------------------------------
    top = issues[:MAX_REBUT_ISSUES]
    if len(issues) > len(top):
        r.emit(3, "system", f"한 명만 짚은 작은 지적 {len(issues) - len(top)}개는 반박 없이 남겨 둬요.")
    assign: dict[int, list[dict]] = {}
    for i in top:
        raiser = by_no[i["seats"][0]]
        pool = [s for s in seats if s.no not in i["seats"] or s.no == raiser.no]
        for s in rebuttal_candidates(pool, raiser, 2):
            assign.setdefault(s.no, []).append(i)
    if assign:
        r.emit(3, "system", f"다른 모델 심사위원 {len(assign)}명이 지적을 다시 보고 있어요.")
    jobs = [(by_no[no], providers[by_no[no].model], rebut_prompt(prefix, by_no[no], lst)) for no, lst in sorted(assign.items())]
    by_n = {i["n"]: i for i in issues}
    for seat, data, err in r.ask_all(jobs):
        if err:
            r.emit(3, "system", f"{_seat_name(seat)} 답을 받지 못했어요. {err}", seat)
            continue
        mine = {i["n"] for i in assign[seat.no]}
        for ans in (data.get("answers") if isinstance(data, dict) else None) or []:
            if not isinstance(ans, dict):
                continue
            try:
                n = int(str(ans.get("issue")).lstrip("#"))
            except (TypeError, ValueError):
                continue
            if n not in mine:
                continue
            iid = by_n[n]["id"]
            stance = ans.get("stance") if ans.get("stance") in ("agree", "rebut", "partly") else "agree"
            quote = _s(ans.get("quote"))
            if quote and quote not in evidence:
                quote = ""             # 답·카드에 없는 근거는 근거로 치지 않는다
            text = _s(ans.get("text")) or {"agree": "지적에 동의해요.", "rebut": "반박해요.", "partly": "일부만 맞아요."}[stance]
            by_n[n]["rebuts"].append({"seat": seat.no, "model": seat.model, "role": seat.role,
                                         "stance": stance, "quote": quote, "text": text})
            r.emit(3, "counter" if stance == "agree" else "rebut", text, seat, issue_id=iid, quote=quote or None, stance=stance)

    r.round = 4
    # 4. 판정 ------------------------------------------------------------
    tally = {"kept": 0, "partly": 0, "resolved": 0}
    for i in issues:
        rb = i["rebuts"]
        if any(x["stance"] == "rebut" and x["quote"] for x in rb):
            status = "resolved"
        elif any(x["stance"] in ("rebut", "partly") for x in rb):
            status = "partly"
        else:
            status = "kept"
        i["status"] = status
        tally[status] += 1
        conn.execute("UPDATE review_issues SET status = ?, rebutted_by_json = ? WHERE id = ?",
                     (status, json.dumps(rb, ensure_ascii=False), i["id"]))
        r.emit(4, "verdict", f"{i['title']}: {STATUS_LABEL[status]}", issue_id=i["id"])
    conn.commit()

    left = [i for i in issues if i["status"] != "resolved"]
    interview: list[str] = []
    if left:
        r.emit(4, "system", f"남은 지적 {len(left)}개에 고친 문장을 만들고 있어요.")
        p = _fixer(conn, providers)
        for _tag, data, err in r.ask_all([("fix", p, fix_prompt(prefix, left, length_rule(a["text"], _limit(conn, a))))]):
            if err:
                r.emit(4, "system", f"고친 문장을 받지 못했어요. 지적은 그대로 남겨 둬요. {err}")
                data = {}
            by_left = {i["n"]: i for i in left}
            for f in (data.get("fixes") if isinstance(data, dict) else None) or []:
                if not isinstance(f, dict):
                    continue
                try:
                    i = by_left.get(int(str(f.get("issue")).lstrip("#")))
                except (TypeError, ValueError):
                    i = None
                if i is None:
                    continue
                fix, need = plain(_s(f.get("fix"))), _s(f.get("need_info"))
                if fix and i["quote"]:
                    conn.execute("UPDATE review_issues SET suggestion_after = ? WHERE id = ?", (fix, i["id"]))
                if need and need not in i["need"]:
                    i["need"].insert(0, need)
            interview = [_s(x) for x in (data.get("interview") if isinstance(data, dict) else None) or [] if _s(x)][:3]
        for i in left:
            if not i["need"]:
                continue
            conn.execute("UPDATE review_issues SET need_info = ? WHERE id = ?", (i["need"][0], i["id"]))
            if i["status"] == "kept":  # 아무도 반박하지 못한 지적은 바로 질문으로(일부 풀린 건 동생이 고른다)
                _send_question(conn, q, i["id"], i["need"][0])
        conn.commit()

    result = {"seats": seat_counts(seats), "raised": len(raised), "issues": len(issues), "clean": clean,
              "answered": answered, "calls": r.calls, "interview": interview, **tally}
    conn.execute("UPDATE reviews SET status = 'done', result_json = ?, finished_at = ? WHERE id = ?",
                 (json.dumps(result, ensure_ascii=False), _now(), r.rid))
    conn.commit()
    n_left = tally["kept"] + tally["partly"]
    r.emit(4, "system", f"심사를 마쳤어요. 고칠 곳 {n_left}곳이 남았어요." if n_left else "심사를 마쳤어요. 남은 지적이 없어요.")


def _send_question(conn, q, iid: int, ask: str) -> int | None:
    from app.services.postings.draft import _add_gap
    gid = _add_gap(conn, q["posting_id"], q, None, "note", "did", ask, "모의 심사에서 나온 질문")
    qq = conn.execute("SELECT id FROM questions WHERE origin = 'essay' AND origin_id = ?", (gid,)).fetchone()
    conn.execute("UPDATE review_issues SET question_id = ? WHERE id = ?", (qq[0] if qq else None, iid))
    conn.commit()
    return qq[0] if qq else None


def send_question(conn: sqlite3.Connection, rid: int, iid: int) -> int:
    """결과 화면 「질문 보내기」. 고치려면 필요한 사실을 「답변할 질문」으로 보낸다."""
    i = conn.execute("SELECT * FROM review_issues WHERE id = ? AND review_id = ?", (iid, rid)).fetchone()
    if i is None or not i["need_info"]:
        raise KeyError(iid)
    if i["question_id"]:
        return i["question_id"]
    q = conn.execute("""SELECT q.* FROM reviews r JOIN essay_answers a ON a.id = r.essay_answer_id
                        JOIN essay_questions q ON q.id = a.essay_question_id WHERE r.id = ?""", (rid,)).fetchone()
    return _send_question(conn, q, iid, i["need_info"])


def refix(conn: sqlite3.Connection, rid: int, iid: int, providers: dict[str, Provider], facts: str = "") -> bool:
    """결과 화면에서 한 지적만 다시 고친 문장을 받는다(AI 1번). facts: 지원자가 방금 답한 사실.
    고친 문장을 받으면 True. 그래도 사실이 모자라면 need_info 만 새 질문으로 바꾸고 False."""
    from app.services.llm.client import complete_json
    i = conn.execute("SELECT * FROM review_issues WHERE id = ? AND review_id = ?", (iid, rid)).fetchone()
    quote = (i["quote"] or i["suggestion_before"]) if i is not None else None   # 빠른 검토는 suggestion_before 에 구절
    if not quote:
        raise KeyError(iid)
    a = conn.execute("SELECT a.* FROM reviews r JOIN essay_answers a ON a.id = r.essay_answer_id WHERE r.id = ?",
                     (rid,)).fetchone()
    prompt = fix_prompt(shared_prefix(conn, a), [{"n": 1, "quote": quote, "title": i["title"], "detail": i["detail"] or ""}],
                        length_rule(a["text"], _limit(conn, a)), facts.strip())
    data = complete_json(conn, _fixer(conn, providers), "review_panel_fix", VERSION, prompt)
    fixes = data.get("fixes") if isinstance(data, dict) else None
    f = next((x for x in fixes or [] if isinstance(x, dict)), {})
    fix, need = plain(_s(f.get("fix"))), _s(f.get("need_info"))
    if fix:
        conn.execute("UPDATE review_issues SET suggestion_after = ?, suggestion_before = COALESCE(suggestion_before, quote) "
                     "WHERE id = ?", (fix, iid))
    elif need and need != i["need_info"]:
        conn.execute("UPDATE review_issues SET need_info = ?, question_id = NULL WHERE id = ?", (need, iid))
    conn.commit()
    return bool(fix)


def answer_issue(conn: sqlite3.Connection, rid: int, iid: int, text: str, providers: dict[str, Provider]) -> bool:
    """「알려 주고 고치기」: 답은 그 질문(→ 경험 카드·장부)에 넣고, 그 사실로 이 지적의 고친 문장을 받는다."""
    from app.services.questions import experience as eq
    text = text.strip()
    if not text:
        raise ValueError("알려 줄 내용을 적어 주세요.")
    i = conn.execute("SELECT * FROM review_issues WHERE id = ? AND review_id = ?", (iid, rid)).fetchone()
    if i is None:
        raise KeyError(iid)
    qid = i["question_id"] or (send_question(conn, rid, iid) if i["need_info"] else None)
    if qid:
        q = conn.execute("SELECT status FROM questions WHERE id = ?", (qid,)).fetchone()
        if q and q["status"] in ("open", "later"):
            eq.answer(conn, qid, text)
    if not (i["quote"] or i["suggestion_before"]):      # 답 전체를 짚은 지적은 넣을 자리가 없어 장부에만 남긴다
        return False
    return refix(conn, rid, iid, providers, text)


def unknown_issue(conn: sqlite3.Connection, rid: int, iid: int) -> None:
    """「몰라요」: 질문은 「잘 모르겠어요」로 닫고(다시 안 물음), 이 지적은 그대로 둔다."""
    from app.services.questions import experience as eq
    i = conn.execute("SELECT question_id FROM review_issues WHERE id = ? AND review_id = ?", (iid, rid)).fetchone()
    if i is None:
        raise KeyError(iid)
    if i["question_id"]:
        q = conn.execute("SELECT status FROM questions WHERE id = ?", (i["question_id"],)).fetchone()
        if q and q["status"] in ("open", "later"):
            eq.mark(conn, i["question_id"], "unknown")
    dismiss(conn, rid, iid)


def dismiss(conn: sqlite3.Connection, rid: int, iid: int) -> None:
    """결과 화면 「넘어가기」. 지우지 않고 남은 지적에서만 뺀다."""
    conn.execute("UPDATE review_issues SET dismissed = 1 WHERE id = ? AND review_id = ?", (iid, rid))
    conn.commit()


def _same(g: dict, it: dict) -> bool:
    a, b = g["quote"], it["quote"]
    if a and b:
        return a == b or a in b or b in a
    if not a and not b:
        return g["title"].replace(" ", "") == it["title"].replace(" ", "")
    return False


def _fixer(conn, providers: dict[str, Provider]) -> Provider:
    chosen = get_setting(conn, "llm.review") or get_setting(conn, "llm.default")
    if chosen in providers:
        return providers[chosen]
    return next(providers[m] for m in ("claude", "gemini", "gpt") if m in providers)


# ---------------------------------------------------------------- 화면용

def events(conn: sqlite3.Connection, rid: int, after: int = 0) -> list[dict]:
    out = []
    rows = conn.execute("""SELECT e.*, i.no AS issue_no, i.title AS issue_title, i.raised_by_json
                           FROM review_events e LEFT JOIN review_issues i ON i.id = e.issue_id
                           WHERE e.review_id = ? AND e.seq > ? ORDER BY e.seq""", (rid, after))
    for e in rows:
        d = dict(e)
        d["raised"] = len(json.loads(d.pop("raised_by_json") or "[]"))
        d["role_label"] = ROLE_LABEL.get(d["role"] or "", "")
        d["initial"] = ROLE_INITIAL.get(d["role"] or "", "")
        d["who"] = (f"{d['seat']}번 {d['role_label']}" if d["seat"] else "진행")
        d["model_label"] = MODEL_LABEL.get(d["model"] or "", "")
        d["round_label"] = ROUND_LABEL[d["round"]]
        out.append(d)
    return out


def status(conn: sqlite3.Connection, rid: int) -> str | None:
    row = conn.execute("SELECT status FROM reviews WHERE id = ?", (rid,)).fetchone()
    return row[0] if row else None


def view(conn: sqlite3.Connection, rid: int) -> dict:
    rv = conn.execute("""SELECT r.*, a.version, a.essay_question_id AS qid, q.posting_id AS pid, q.no, q.text AS q_text, q.char_limit,
                                p.company, p.title AS p_title
                         FROM reviews r JOIN essay_answers a ON a.id = r.essay_answer_id
                         JOIN essay_questions q ON q.id = a.essay_question_id JOIN postings p ON p.id = q.posting_id
                         WHERE r.id = ? AND r.mode = 'panel15'""", (rid,)).fetchone()
    if rv is None:
        raise KeyError(rid)
    d = dict(rv)
    d["result"] = json.loads(d["result_json"] or "{}")
    seats = [Seat(*s[:3]) for s in json.loads(d["config_hash"] or "[]")]
    d["seats"] = [{"no": s.no, "role": s.role, "role_label": ROLE_LABEL[s.role], "initial": ROLE_INITIAL[s.role],
                   "model": s.model, "model_label": MODEL_LABEL[s.model]} for s in seats]
    role_order = {r: k for k, r in enumerate(ROLE_LABEL)}   # 피그마처럼 채용·실무·리더·검증·압박 순서
    d["models"] = [{"model": m, "label": MODEL_LABEL[m],
                    "seats": sorted((x for x in d["seats"] if x["model"] == m), key=lambda x: (role_order[x["role"]], x["no"]))}
                   for m in MODELS if any(x["model"] == m for x in d["seats"])]
    by_no = {x["no"]: x for x in d["seats"]}
    d["answer"] = conn.execute("SELECT text FROM essay_answers WHERE id = ?", (d["essay_answer_id"],)).fetchone()[0]
    sev = {"high": 0, "mid": 1, "low": 2}
    issues = []
    for i in conn.execute("SELECT * FROM review_issues WHERE review_id = ?", (rid,)):
        x = dict(i)
        x["raised_by"] = [by_no[n] for n in json.loads(x["raised_by_json"] or "[]") if n in by_no]
        x["rebuts"] = json.loads(x["rebutted_by_json"] or "[]")
        for rb in x["rebuts"]:
            st = by_no.get(rb["seat"], {})
            rb["who"] = f"{st.get('model_label', '')} · {st.get('role_label', '')}"
        x["agree"] = sum(rb["stance"] == "agree" for rb in x["rebuts"])
        x["status_label"] = STATUS_LABEL.get(x["status"], "")
        issues.append(x)
    issues.sort(key=lambda x: (x["no"] or 0, x["id"]))
    from app.services.postings.essays import with_asks
    d["issues"] = with_asks(conn, issues)
    d["fixed"] = [x for x in issues if x["applied_version"]]
    d["left"] = [x for x in issues if x["status"] != "resolved" and not x["applied_version"] and not x["dismissed"]]
    d["left"].sort(key=lambda x: (x["status"] != "kept", -len(x["raised_by"]), sev.get(x["severity"], 1), x["no"] or 0))
    d["resolved"] = [x for x in issues if x["status"] == "resolved" and not x["applied_version"]]
    d["skipped"] = [x for x in issues if x["dismissed"] and x["status"] != "resolved" and not x["applied_version"]]
    cur = conn.execute("SELECT MAX(version) FROM essay_answers WHERE essay_question_id = ?", (d["qid"],)).fetchone()[0]
    d["stale"] = cur != d["version"]
    last = conn.execute("SELECT text FROM essay_answers WHERE essay_question_id = ? AND version = ?", (d["qid"], cur)).fetchone()
    d["cur_len"] = len(last[0]) if last else len(d["answer"])      # 고친 문장을 넣으면 몇 자가 되는지 보여 주려고
    return d


def latest_for(conn: sqlite3.Connection, qid: int) -> dict | None:
    row = conn.execute("""SELECT r.id, r.status, r.result_json, a.version FROM reviews r
                          JOIN essay_answers a ON a.id = r.essay_answer_id
                          WHERE a.essay_question_id = ? AND r.mode = 'panel15' ORDER BY r.id DESC LIMIT 1""",
                       (qid,)).fetchone()
    if row is None:
        return None
    d = dict(row)
    # 결과 화면의 「남은 지적」과 같은 기준(고친 문장을 넣었거나 넘어간 지적은 뺀다). 심사 끝난 때의 숫자를 쓰지 않는다.
    c = conn.execute("""SELECT COUNT(*),
                          SUM(status = 'resolved'),
                          SUM(status != 'resolved' AND applied_version IS NOT NULL),
                          SUM(status != 'resolved' AND applied_version IS NULL AND COALESCE(dismissed, 0) = 1),
                          SUM(status != 'resolved' AND applied_version IS NULL AND COALESCE(dismissed, 0) = 0)
                        FROM review_issues WHERE review_id = ?""", (d["id"],)).fetchone()
    d["total"], d["rebutted"], d["applied"], d["kept"], d["left"] = (int(x or 0) for x in c)
    return d
