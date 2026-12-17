// 옆 패널. 지금 보는 탭 하나만 다루고, 이 PC 안의 앱(127.0.0.1:47615)에만 말을 건다.
const APP = "http://127.0.0.1:47615";
const $ = (id) => document.getElementById(id);
const st = { tabId: null, url: "", rows: [], steps: [], frames: {}, now: -1, pid: null, guiding: false, fields: [], watch: false, open: null };

// ---------------------------------------------------------------- 앱과 말하기
async function api(path, body) {
  const opt = { method: body ? "POST" : "GET", headers: { "X-SJH": "1" } };
  if (body) { opt.headers["Content-Type"] = "application/json"; opt.body = JSON.stringify(body); }
  let r;
  try { r = await fetch(APP + path, opt); }
  catch (e) { $("off").hidden = false; throw new Error("앱이 꺼져 있어요. 커리어원장를 먼저 켜 주세요."); }
  $("off").hidden = true;
  const j = await r.json().catch(() => ({}));
  if (!r.ok || j.ok === false) throw Object.assign(new Error(j.msg || "앱이 요청을 받지 못했어요."), { pick: !!j.pick });
  return j;
}

// 화면 밝기는 앱 설정을 따른다. 다음에 패널을 열 때 깜빡이지 않게 마지막 값을 기억해 둔다
function theme(t) {
  if (t !== "dark" && t !== "light") return;
  document.documentElement.dataset.theme = t;
  chrome.storage.local.set({ theme: t });
}
chrome.storage.local.get("theme").then((o) => { if (o.theme) document.documentElement.dataset.theme = o.theme; });

// 도는 동안: 버튼 안에 도는 표시 + 「…하는 중 · N초」, 버튼은 막고 안내 글은 그대로. 돌려받은 함수로 끝낸다
function busy(btn, label, out, text) {
  const was = btn.textContent, t0 = Date.now();
  btn.disabled = true; btn.classList.add("is-busy"); btn.setAttribute("aria-busy", "true");
  btn.textContent = "";
  const spin = document.createElement("span"); spin.className = "spin"; spin.setAttribute("aria-hidden", "true");
  const words = document.createElement("span");
  btn.append(spin, words);
  const tick = () => { const s = Math.round((Date.now() - t0) / 1000); words.textContent = s >= 3 ? `${label} · ${s}초` : label; };
  tick();
  const iv = setInterval(tick, 1000);
  if (out && text) out.textContent = text;
  let done = false;
  return () => {
    if (done) return; done = true;
    clearInterval(iv);
    btn.classList.remove("is-busy"); btn.removeAttribute("aria-busy");
    btn.textContent = was; btn.disabled = false;
  };
}

async function hello() {
  try {
    const j = await api("/ext/hello?url=" + encodeURIComponent(st.url));
    theme(j.theme);
    const sel = $("posting"), keep = sel.value;
    sel.length = 1;
    for (const p of j.postings) sel.add(new Option(p.label + (p.deadline ? ` · ~${p.deadline.slice(5)}` : ""), p.id));
    save_list(j.postings);
    const saved = await host_pid();
    const want = keep || saved || j.match || "";
    if ([...sel.options].some((o) => o.value === String(want))) sel.value = String(want);
    st.pid = sel.value ? Number(sel.value) : null;
    if (!j.postings.length) say("앱에 공고가 아직 없어요. 「공고 저장」에서 먼저 공고를 저장해 주세요.");
  } catch (e) { /* 배너가 알려 준다 */ }
}

const host = () => { try { return new URL(st.url).hostname.replace(/^www\./, ""); } catch (e) { return ""; } };
async function host_pid() { const h = host(); if (!h) return null; const o = await chrome.storage.local.get("hosts"); return (o.hosts || {})[h] || null; }
async function remember_pid(pid) { const h = host(); if (!h) return; const o = await chrome.storage.local.get("hosts"); const hs = o.hosts || {}; hs[h] = pid; await chrome.storage.local.set({ hosts: hs }); }

// ---------------------------------------------------------------- 탭 따라가기
// 백그라운드와 끈을 잇고 있어야 패널을 닫을 때 백그라운드가 표시를 지운다. 백그라운드는 30초쯤 조용하면 잠들어 끈이 끊기므로
// 20초마다 신호를 보내 깨워 두고, 그래도 끊기면 바로 다시 이어 보고 있는 탭을 다시 알린다
let port = null;
const hello_bg = () => { if (st.tabId != null) port.postMessage({ tabId: st.tabId, windowId: st.windowId }); };
const bg = () => {
  if (!port) {
    port = chrome.runtime.connect({ name: "sjh-panel" });
    port.onDisconnect.addListener(() => { port = null; setTimeout(() => { try { bg(); hello_bg(); } catch (e) {} }, 300); });
  }
  return port;
};
setInterval(() => { try { bg().postMessage({ ping: 1 }); } catch (e) {} }, 20000);
// 패널이 닫히는 순간에도 직접 지워 본다(닫히며 끝까지 못 갈 수 있어 백그라운드가 한 번 더 지운다)
addEventListener("pagehide", () => { if (st.tabId != null) call_all("clear").catch(() => {}); });

async function follow(tab) {
  if (!tab) return;
  const moved = tab.id !== st.tabId || tab.url !== st.url;
  if (moved && st.tabId != null) await call_all("clear").catch(() => {});
  if (tab.id !== st.tabId) st.watch = false;   // 다른 탭이면 저절로 다시 읽기를 멈춘다
  st.tabId = tab.id;
  st.windowId = tab.windowId;
  try { bg(); hello_bg(); } catch (e) {}   // 패널을 닫으면 백그라운드가 이 탭의 표시를 지운다
  st.url = tab.url || "";
  $("tab-title").textContent = tab.title || "(제목 없음)";
  $("tab-host").textContent = host() || st.url.split(":")[0];
  $("tab-icon").src = tab.favIconUrl || "icon16.png";
  if (moved) { reset(); hello(); }
}

let mapRun = 0;   // 지도 기다리기 차례(다시 읽거나 탭을 옮기면 늘려 앞 기다리기를 멈춤)
const unlock = () => { if (st.unlock) { st.unlock(); st.unlock = null; } };

function reset(text) {
  $("suggestions").replaceChildren();
  mapRun++; unlock();   // 다른 탭·화면: 지도 기다리기를 멈추고 단추를 돌려놓는다
  st.rows = []; st.steps = []; st.now = -1; st.frames = {}; st.fields = [];
  $("result").hidden = true;
  say(text || "지원서 화면에서 「이 화면 읽기」를 누르면 칸을 내 자료와 맞춰 볼게요.");
}

async function current() {
  const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
  return tab;
}

chrome.tabs.onActivated.addListener(async () => follow(await current()));
chrome.tabs.onUpdated.addListener(async (id, info, tab) => {
  if (id !== st.tabId) return;
  // 이 탭을 한 번 읽었으면, 다음 화면(주소가 같아도)으로 넘어갈 때마다 다 뜨면 다시 읽는다. 자소서 문항 화면도 저절로 가져온다
  if (info.url && info.url !== st.url) {
    const again = st.guiding || st.watch;
    await follow(tab);
    if (again) { st.guiding = false; say("새 화면이에요. 다 뜨면 다시 읽어 올게요."); st.autoread = true; }
    return;
  }
  if (info.status === "loading" && st.watch) st.autoread = true;
  if (info.title || info.favIconUrl) { $("tab-title").textContent = tab.title || ""; if (tab.favIconUrl) $("tab-icon").src = tab.favIconUrl; }
  if (info.status === "complete" && st.autoread) { st.autoread = false; read(); }
});

// ---------------------------------------------------------------- 화면에 붙은 스크립트 부르기
async function inject() {
  await chrome.scripting.executeScript({ target: { tabId: st.tabId, allFrames: true }, files: ["content.js"] });
  // 사이트의 알림창(alert·confirm)은 페이지를 멈춰 세운다. 앱이 채우는 동안(html 의 data-sjh-run)에만 가로채서
  // alert 는 글만 남기고 넘어가고, confirm 은 「아니요」로 두고 글을 남겨 앱이 멈추고 동생에게 묻게 한다. 채우지 않을 땐 그대로
  await chrome.scripting.executeScript({ target: { tabId: st.tabId, allFrames: true }, world: "MAIN", func: () => {
    if (window.__sjhDlg) return;
    window.__sjhDlg = true;
    const on = () => document.documentElement.dataset.sjhRun === "1";
    const note = (kind, m) => {
      const h = document.documentElement, old = JSON.parse(h.dataset.sjhDlg || "[]");
      old.push([kind, String(m == null ? "" : m).slice(0, 200)]);
      h.dataset.sjhDlg = JSON.stringify(old.slice(-10));
    };
    const A = window.alert, C = window.confirm;
    window.alert = function (m) { if (on()) { note("alert", m); return undefined; } return A.apply(this, arguments); };
    window.confirm = function (m) { if (on()) { note("confirm", m); return false; } return C.apply(this, arguments); };
  } }).catch(() => {});
}

async function call(frameId, name, ...args) {
  const [r] = await chrome.scripting.executeScript({
    target: { tabId: st.tabId, frameIds: [frameId] },
    func: (n, a) => (window.__sjh ? window.__sjh[n](...a) : null), args: [name, args] });
  return r ? r.result : null;
}

async function call_all(name, ...args) {
  return chrome.scripting.executeScript({
    target: { tabId: st.tabId, allFrames: true },
    func: (n, a) => (window.__sjh ? window.__sjh[n](...a) : null), args: [name, args] });
}

function say(t) { $("msg").textContent = t; }

// ---------------------------------------------------------------- 이 화면 읽기
async function scan_plan() {
  const res = await call_all("scan", "f");
  const fields = [];
  st.frames = {};
  for (const fr of res) for (const f of fr.result || []) { st.frames[f.sjh] = fr.frameId; fields.push(f); }
  st.fields = fields;
  // 화면 개요(값 없음): 앱이 AI 에 한 번 보여 주고 화면 지도(무엇이 무엇인지·줄 늘리는 방법)를 받는다. 같은 모양이면 기억한 답
  const outline = (await call_all("outline").catch(() => [])).map((fr) => fr && fr.result).filter(Boolean);
  const j = await api("/ext/plan", { pid: st.pid, url: st.url, fields, outline });
  st.rows = j.rows || [];
  return j;
}

async function read() {
  if (!st.pid) return say("먼저 어느 공고에 지원하는지 골라 주세요.");
  if (st.reading) return;
  st.reading = true;
  const stop = busy($("read"), "화면을 읽는 중");
  say("화면의 칸을 읽고 내 자료와 맞추고 있어요. 보통 5~30초 걸려요.");
  try {
    await inject();
    let j = await scan_plan();
    // 장부 줄이 화면 줄보다 많은 묶음(자격증 3개인데 칸은 1줄): 「+」를 눌러 줄을 만들고 한 번 더 읽는다
    if ((j.more || []).length) {
      st.filling = true;   // 줄을 만드는 동안 생긴 칸 때문에 또 읽지 않게
      let added = 0;
      try {
        for (const m of j.more) added += (await (m.btn ? call(st.frames[m.sjh], "rowBtn", m.btn, m.add)
          : call(st.frames[m.sjh], "addRows", m.sjh, m.add, m.prefix)).catch(() => 0)) || 0;
      } finally { setTimeout(() => { st.filling = false; }, 1500); }
      if (added) {
        j = await scan_plan();
        j.msg = `「+」를 눌러 칸 ${added}줄을 더 만들었어요. ` + (j.msg || "");
      }
    }
    build();
    say(j.msg);
    wait_map(j.mapping);
    st.watch = true;
    st.open = j.open || null;
    $("essays").hidden = !j.essays_added;
  } catch (e) {
    say(/Cannot access|cannot be scripted|chrome:\/\//i.test(String(e.message)) ? "이 탭은 읽을 수 없어요. 지원서 사이트 탭에서 눌러 주세요." : e.message);
  } finally { stop(); setTimeout(() => { st.reading = false; }, 1500); }   // 읽는 동안 붙인 표시로 생긴 변화는 무시
}

// 처음 보는 화면: 목록은 규칙으로 바로 보여 주고, 앱이 AI 화면 지도를 뒤에서 만드는 동안 「차례대로 하기」·「앱 칸 한 번에 채우기」를
// 「AI 확인 중」으로 잠가 둔다(몇 초째인지는 위 안내 한 줄). 지도가 오면 한 번 다시 맞추고 켠다. 지도를 못 만들거나 너무 오래 걸리면 규칙대로 켠다
// (기억한 지도가 있거나 AI 가 연결 안 됐으면 mapping 이 false 라 기다리지 않는다)
async function wait_map(mapping) {
  const me = ++mapRun;
  unlock();
  if (!mapping) return;
  // 좁은 패널에서 단추 둘이 나란히라 단추 안 글은 짧게(초는 안 붙임), 몇 초째인지는 위 안내 한 줄에
  const go = $("go"), all = $("all"), wasGo = go.textContent, t0 = Date.now();
  go.disabled = all.disabled = true; go.classList.add("is-busy"); go.setAttribute("aria-busy", "true");
  go.innerHTML = '<span class="spin" aria-hidden="true"></span><span>AI 확인 중</span>';
  const tick = () => { const s = Math.round((Date.now() - t0) / 1000);
    say(`AI가 이 화면을 보는 중이에요${s >= 3 ? ` · ${s}초` : ""}. 처음 한 번만 20~40초 걸리고, 다 되면 단추가 켜져요.`); };
  tick();
  const iv = setInterval(tick, 1000);
  st.unlock = () => { clearInterval(iv); go.textContent = wasGo; go.classList.remove("is-busy"); go.removeAttribute("aria-busy"); go.disabled = all.disabled = false; };
  const tab = st.tabId, until = Date.now() + 90000;
  let j = null;
  while (Date.now() < until) {
    await new Promise((ok) => setTimeout(ok, 3000));
    if (me !== mapRun || st.tabId !== tab) return;   // 다시 읽었거나 다른 탭: 그쪽이 맡는다
    if (st.reading) continue;
    j = await scan_plan().catch(() => null);
    if (me !== mapRun) return;
    if (!j || !j.mapping) break;
  }
  if (me !== mapRun) return;
  if (j) build();   // 다시 읽으면 칸 표시(data-sjh)가 새로 붙으므로 단계도 새 표시로
  if (j && j.mapped) say(j.msg);
  else say("AI 화면 지도를 못 만들어서 규칙으로 맞춘 대로 할게요. " + ((j && j.msg) || ""));
  unlock();
}

const label = (r) => (r.row_no ? `${(r.section || "").split(" > ").pop()} ${r.row_no} · ` : "") + (r.label || "(이름표 없음)");

function tip(r) {
  if (r.type === "password") return "비밀번호는 직접 입력해 주세요. 앱은 읽지도 저장하지도 않아요";
  if (r.type === "checkbox") return r.choices > 1 ? "보기 중에서 직접 골라 주세요" : "내용을 읽고 직접 체크해 주세요";
  return r.why || "여기는 직접 입력해 주세요";
}

function build() {
  st.steps = [];
  for (const r of st.rows) {
    if (r.status === "filled" || r.status === "none" || r.why === "이름표가 없는 칸이에요") continue;   // none: 내 이력에 없는 묶음(대학원 …)
    if (r.status === "ready") {
      const last = st.steps[st.steps.length - 1];
      if (last && last.who === "app") last.rows.push(r); else st.steps.push({ who: "app", rows: [r] });
    } else st.steps.push({ who: "me", rows: [r] });
  }
  const n = (w) => st.steps.filter((s) => s.who === w).reduce((a, s) => a + s.rows.length, 0);
  $("n-app").textContent = n("app");
  $("n-me").textContent = n("me");
  $("n-done").textContent = st.rows.filter((r) => r.status === "filled").length;
  $("result").hidden = false;
  st.now = -1;
  draw();
  mark();
}

async function mark() {
  const by = {};
  for (const s of st.steps) for (const r of s.rows) (by[st.frames[r.sjh]] ||= []).push([r.sjh, s.who]);
  for (const [fid, list] of Object.entries(by)) await call(Number(fid), "mark", list).catch(() => {});
  // 직접 입력한 값은 패널에 저장 후보로 표시한다(자소서·비밀번호·파일·체크 빼고)
  const learn = {};
  for (const r of st.rows) if (r.kind !== "essay" && r.kind !== "skip") (learn[st.frames[r.sjh]] ||= []).push(r.sjh);
  for (const [fid, list] of Object.entries(learn)) await call(Number(fid), "learn", list).catch(() => {});
}

function remember(sjh, value) {
  const row = st.rows.find((r) => r.sjh === sjh);
  const pid = st.pid;
  suggestEdit($("suggestions"), row, value, (edit) => api("/ext/typed", {pid, ...edit}), say);
}

function draw() {
  const ol = $("steps");
  ol.textContent = "";
  st.steps.forEach((s, i) => {
    const li = document.createElement("li");
    li.className = "step" + (s.who === "app" ? " is-app" : "") + (i === st.now ? " is-now" : "") + (s.done ? " is-done" : "");
    const head = document.createElement("div");
    head.className = "step__head";
    const who = document.createElement("span");
    who.className = "who" + (s.who === "app" ? " is-app" : "");
    who.textContent = s.who === "app" ? "앱" : s.who === "wait" ? "먼저" : s.who === "hold" ? "멈춤" : "직접";
    const lab = document.createElement("span");
    lab.className = "step__label";
    lab.textContent = s.who === "app" || s.who === "hold" ? s.rows.map((r) => r.label).join(" · ") : label(s.rows[0]);
    head.append(who, lab);
    li.append(head);
    const why = document.createElement("p");
    why.className = "step__why";
    why.textContent = s.who === "app" ? `${s.rows.length}칸을 내 자료로 채워요`
      : s.who === "wait" ? "앞의 구분 칸(졸업 구분 등)을 고르면 이어서 채워요"
      : s.who === "hold" ? `남은 ${s.rows.length}칸은 「이어서 채우기」를 누르면 넣어요` : tip(s.rows[0]);
    li.append(why);
    if (i === st.now && s.who === "hold") {
      const acts = document.createElement("div");
      acts.className = "step__acts";
      const go = document.createElement("button"); go.className = "btn btn--primary btn--sm"; go.textContent = "이어서 채우기";
      go.onclick = () => resume();
      acts.append(go);
      li.append(acts);
    }
    if (i === st.now && s.who === "me") {
      const acts = document.createElement("div");
      acts.className = "step__acts";
      const ok = document.createElement("button"); ok.className = "btn btn--primary btn--sm"; ok.textContent = "다 했어요";
      ok.onclick = () => next(i);
      const skip = document.createElement("button"); skip.className = "btn btn--weak btn--sm"; skip.textContent = "건너뛰기";
      skip.onclick = () => next(i);
      acts.append(ok, skip);
      li.append(acts);
    }
    li.onclick = (e) => { if (e.target.tagName !== "BUTTON" && s.who === "me") { st.guiding = true; run(i); } };
    ol.append(li);
  });
  if (st.now >= st.steps.length && st.steps.length) {
    const end = document.createElement("li");
    end.className = "end";
    end.textContent = "여기까지 채웠어요. 창에서 내용을 확인하고 「다음」이나 「제출」은 직접 눌러 주세요.";
    ol.append(end);
  }
  const li = ol.querySelector(".is-now");
  if (li) li.scrollIntoView({ block: "nearest" });
}

// ---------------------------------------------------------------- 차례대로 하기
const PICK = {
  invalid: () => "입력 형식이나 사이트 오류 표시를 확인해 주세요.",
  unselected: () => "글자는 있지만 검색 결과 선택이 끝나지 않았어요. 직접 골라 주세요.",
  many: (v) => `검색 결과가 여러 개예요. 「${v}」에 맞는 걸 골라 주세요`,
  none: (v) => `「${v}」로 찾지 못했어요. 검색 창에서 직접 골라 주세요`,
  nopopup: (v) => `검색 버튼을 눌러 「${v}」를 찾아 골라 주세요`,
  picked: (v) => `「${v}」를 골랐어요. 창에서 맞게 들어갔는지 확인해 주세요`,
  off: (v) => `아직 꺼진 칸이에요. 앞의 구분을 고른 뒤 「${v}」를 찾아 골라 주세요`,
  combo: (v) => `목록을 눌러 「${v}」에 맞는 걸 골라 주세요`,
  picker: (v) => `달력을 눌러 「${v}」를 직접 골라 주세요`,
};

// 사이트별 요령: 그 사이트에서 먹힌 날짜 모양 같은 것. 다음에 같은 사이트를 만나면 그 모양부터 넣는다
const validTips = (tips) => Object.fromEntries(Object.entries(tips || {}).filter(([k, v]) =>
  /^date:[0-9a-f]{8}$/.test(k) && ["dot", "dash", "compact", "slash"].includes(v)));
async function tips_get() { const h = host(); const o = await chrome.storage.local.get("tipsV2"); return validTips((o.tipsV2 || {})[h]); }
async function tips_add(t) {
  const h = host(); if (!h || !t) return;
  const o = await chrome.storage.local.get("tipsV2"); const all = o.tipsV2 || {};
  const merged = { ...validTips(all[h]), ...validTips(t) };
  for (const [key, value] of Object.entries(t)) if (value === null) delete merged[key];
  all[h] = Object.fromEntries(Object.entries(merged).slice(-200));
  await chrome.storage.local.set({ tipsV2: Object.fromEntries(Object.entries(all).slice(-60)) });
}
const HELD = { confirm: "사이트가 확인을 물어서 멈췄어요. 앱은 「아니요」로 두었어요. 직접 확인한 뒤 「이어서 채우기」를 눌러 주세요.",
  human: "화면을 직접 만지셔서 멈췄어요. 하던 걸 마치고 「이어서 채우기」를 눌러 주세요.",
  blocked: "창이 떠 있어서 멈췄어요. 창을 닫거나 다 고른 뒤 「이어서 채우기」를 눌러 주세요.",
  panel: "멈췄어요. 「이어서 채우기」를 누르면 남은 칸부터 넣어요." };

// 줄 적기 덩어리(자격증/수상 「구분 → 칸 → 입력사항 저장」): 장부 줄마다 구분을 고르고, 그 덩어리만 다시 읽어 앱이 칸 값을 정하고,
// 채운 뒤 지도가 짚은 덩어리 안 저장 단추를 누른다. 이미 쌓인 줄(덩어리 글에 이름이 있음)은 건너뛴다.
// 무엇이든 애매하면(구분 보기가 없음·나온 칸을 모름·칸을 못 넣음) 저장을 누르지 않고 멈춰 짚는다
async function fill_lines(r, tips) {
  const fid = st.frames[r.sjh];
  const box = await call(fid, "lineBox", r.sjh, r.line_btn, r.line_gated !== false).catch(() => null);
  if (!box) return { done: 0, why: "구분을 골라 직접 적고 저장 단추를 눌러 주세요" };
  const n = (x) => (x || "").replace(/[\s\-.()·,\/]/g, "").toLowerCase();
  let done = 0;
  for (const e of r.lines) {
    const what = e.name || e.sec;
    if (await call(fid, "listed", box, e).catch(() => false)) continue;   // 이미 쌓인 줄(이름, 또는 기관+연월)
    if (r.line_gated !== false) {
      let g = await call(fid, "gate", box, e.words).catch(() => "none");
      if (g && g.many) {   // 보기 여럿(대학교(2,3년)·(4년)): 앱이 그 줄에 맞는 하나를 정한다
        const p = await api("/ext/gatepick", { pid: st.pid, line: e, options: g.many }).catch(() => ({}));
        g = p.pick ? await call(fid, "gate", box, [p.pick]).catch(() => "none") : "many";
      }
      if (g !== "ok") return { done, why: `구분에서 「${e.words[0]}」에 맞는 것을 골라 「${what}」를 적고 저장 단추를 눌러 주세요` };
      await new Promise((ok) => setTimeout(ok, 400));
    }
    const fs = (await call(fid, "scan", "f", box).catch(() => [])) || [];
    for (const f of fs) st.frames[f.sjh] = fid;
    const gate = (fs.find((f) => f.gate) || {}).sjh || "";
    const j = await api("/ext/line", { pid: st.pid, fields: fs, line: e, gate }).catch(() => ({}));
    const ready = (j.rows || []).filter((x) => x.status === "ready" && x.sjh !== gate);
    if (!ready.length) return { done, why: `구분을 고른 뒤 나온 칸을 앱이 못 알아봤어요. 「${what}」를 적고 저장 단추를 눌러 주세요` };
    const res = (await call(fid, "fillSteps", ready.map((x) => ({ sjh: x.sjh, value: x.value, hint: x.hint })), false, tips).catch(() => null)) || {};
    const bad = ready.filter((x) => res[x.sjh] !== "ok");
    if (bad.length && HELD[res[bad[0].sjh]]) return { done, held: res[bad[0].sjh] };
    if (bad.length) return { done, why: `「${what}」 줄의 칸 ${bad.length}개를 못 넣어서 저장 단추는 누르지 않았어요. 채우고 직접 눌러 주세요` };
    const sv = await call(fid, "pressRow", r.line_btn, box).catch(() => "none");
    if (sv !== "ok") return { done, why: `「${what}」 줄을 채웠는데 저장 단추가 ${sv === "disabled" ? "꺼져 있어요" : "눌리지 않았어요"}. 확인하고 직접 눌러 주세요` };
    done++;
  }
  return { done };
}

async function fill_rows(rows, stop) {
  const groups = [];
  const lines = rows.filter((r) => (r.lines || []).length && r.line_btn);   // 줄 적기 덩어리는 다른 칸을 다 넣은 뒤에
  rows = rows.filter((r) => !lines.includes(r));
  for (const r of rows) {
    const fid = st.frames[r.sjh], last = groups[groups.length - 1];
    if (last && last.fid === fid) last.items.push({ sjh: r.sjh, value: r.value, hint: r.hint }); else groups.push({ fid, items: [{ sjh: r.sjh, value: r.value, hint: r.hint }] });
  }
  let ok = 0, miss = 0;
  const picks = [];   // 검색 창에서 못 고른 칸 → 직접 고르게 짚는다
  const offs = [];    // 아직 꺼진 칸(앞의 「졸업 구분」 같은 칸을 골라야 켜짐) → 그 칸을 고르면 이어서 채운다
  st.filling = true;   // 앱이 넣으면서 켜진 칸 때문에 다시 읽지 않게
  let halted = false;   // 앞 구분 칸을 기다려야 해서 멈춤: 뒤 칸(다른 프레임 포함)은 그 뒤에
  const held = [];   // 동생이 손댔거나 창이 떠 있어 멈춤: 남은 칸은 「이어서 채우기」 뒤에
  let why = "";
  const tips = await tips_get();
  st.running = true;
  for (const g of groups) {
    const res = why ? Object.fromEntries(g.items.map((it) => [it.sjh, why]))
      : halted ? Object.fromEntries(g.items.map((it) => [it.sjh, "later"]))
      : (await call(g.fid, "fillSteps", g.items, !!stop, tips).catch(() => null)) || {};
    if (!why && !halted) { const t = await call(g.fid, "tips").catch(() => null); if (t) Object.assign(tips, validTips(t)); }
    for (const it of g.items) {
      if (res[it.sjh] === "ok") { ok++; continue; }
      const r = rows.find((x) => x.sjh === it.sjh);
      if (r && HELD[res[it.sjh]]) { held.push(r); why ||= res[it.sjh]; continue; }
      if (r && (res[it.sjh] === "off" || res[it.sjh] === "later")) { offs.push(r); if (res[it.sjh] === "later") halted = true; continue; }
      if (r && res[it.sjh] === "dead") { picks.push({ ...r, status: "ask", why: PICK.off(r.value) }); continue; }
      if (r && ["invalid", "unselected"].includes(res[it.sjh])) { picks.push({ ...r, status: "ask", why: PICK[res[it.sjh]]() }); continue; }
      if (r && r.picker) { picks.push({ ...r, status: "ask", why: PICK.picker(r.value) }); continue; }
      if (r && r.combo) { picks.push({ ...r, status: "ask", why: PICK.combo(r.value) }); continue; }
      if (r && r.search) { picks.push({ ...r, status: "ask", why: PICK[res[it.sjh]] ? PICK[res[it.sjh]](r.value) : PICK.none(r.value) }); continue; }
      miss++;
    }
  }
  for (const r of lines) {
    if (why || halted) { (why ? held : offs).push(r); continue; }
    const out = await fill_lines(r, tips);
    ok += out.done;
    if (out.held) { held.push(r); why = out.held; }
    else if (out.why) picks.push({ ...r, status: "ask", why: out.why });
  }
  st.running = false;
  // 채우는 동안 뜬 사이트 알림창 글: 패널에 보여 준다(앱은 「확인」·「아니요」 말고는 아무것도 누르지 않았다)
  const dl = (await call_all("dialogs").catch(() => [])).flatMap((f) => (f && f.result) || []);
  st.dialogs = dl;
  setTimeout(() => { st.filling = false; }, 2500);   // 넣은 뒤 1초 모아 오는 알림까지 무시
  return { ok, miss, picks, offs, held, why };
}

// 멈춘 자리: 남은 칸을 「멈춤」 단계 하나로 두고, 동생이 「이어서 채우기」를 누를 때까지 아무것도 하지 않는다(다시 읽기도 안 함)
function hold(i, held, why) {
  st.held = true;
  st.guiding = false;
  st.steps.splice(i, 0, { who: "hold", rows: held, why });
  st.now = i;
  draw();
  const c = (st.dialogs || []).filter(([k]) => k === "confirm").pop();
  say((HELD[why] || HELD.panel) + (c && c[1] ? ` 사이트가 물은 말: 「${c[1]}」` : ""));
}
function resume() {
  const i = st.steps.findIndex((s) => s.who === "hold" && !s.done);
  if (i < 0) return;
  const s = st.steps[i];
  st.held = false;
  st.steps.splice(i, 1, { who: "app", rows: s.rows });
  st.guiding = true;
  run(i);
}

async function run(i) {
  st.now = i;
  draw();
  if (i >= st.steps.length) {
    st.guiding = false;
    await call_all("clear").catch(() => {});
    await api("/ext/filled", { pid: st.pid }).catch(() => {});
    return finish(true);
  }
  const s = st.steps[i];
  if (s.who === "wait") {
    // 꺼진 칸: 켜는 앞 칸을 짚고 기다렸다가, 고르면 그 칸들을 다시 앱이 채운다
    say("짚은 칸을 먼저 골라 주세요. 고르면 꺼져 있던 칸을 이어서 채울게요.");
    const r = s.rows[0];
    const on = await call(st.frames[r.sjh], "waitOn", r.sjh, `이것부터 골라 주세요 · 고르면 「${(r.label || "").slice(0, 20)}」부터 이어서 채울게요`).catch(() => false);
    if (i !== st.now) return;
    if (on) st.steps[i] = { who: "app", rows: s.rows, tries: (s.tries || 0) + 1, gate: s.gate };
    else st.steps.splice(i, 1, { who: "me", rows: [{ ...s.rows[0], status: "ask", why: PICK.off(s.rows[0].value) }] },
                         ...(s.rows.length > 1 ? [{ who: "app", rows: s.rows.slice(1) }] : []));
    return run(i);
  }
  if (s.who === "app") {
    say(`앱이 ${s.rows.length}칸을 채우고 있어요. 멈추려면 화면을 아무 데나 누르세요.`);
    const { miss, picks, offs, held, why } = await fill_rows(s.rows, true);
    s.done = true;
    if (held.length) { s.rows = s.rows.filter((r) => !held.includes(r)); return hold(i + 1, held, why); }
    const after = [];
    // 꺼진 칸을 만나면 거기서 멈췄다: 켜는 구분 칸부터 짚고(먼저), 고르면 그 칸부터 이어서 채운다.
    // 같은 칸에서 두 번 넘게 막히면 그 칸만 직접 하게 두고 나머지는 계속
    if (offs.length) {
      const gate = offs[0].sjh, tries = s.gate === gate ? (s.tries || 0) : 0;
      if (tries < 2) after.push({ who: "wait", rows: offs, tries, gate });
      else {
        after.push({ who: "me", rows: [{ ...offs[0], status: "ask", why: PICK.off(offs[0].value) }] });
        if (offs.length > 1) after.push({ who: "app", rows: offs.slice(1) });
      }
    }
    after.push(...picks.map((r) => ({ who: "me", rows: [r] })));
    st.steps.splice(i + 1, 0, ...after);
    if (miss) say(`${miss}칸은 넣지 못했어요(선택지가 맞지 않거나 화면이 바뀜). 창에서 직접 확인해 주세요.`);
    return run(i + 1);
  }
  const r = s.rows[0];
  say("주황색으로 짚은 칸을 직접 해 주세요. 하고 나면 다음으로 넘어가요.");
  const shown = await call(st.frames[r.sjh], "point", r.sjh, `${(r.label || "").slice(0, 30)} · ${tip(r)}`, i, r.status === "ask").catch(() => false);
  if (!shown) next(i);   // 칸이 사라졌으면 넘어간다
}

function next(i, value) {
  if (i !== st.now) return;
  const s = st.steps[i];
  s.done = true;
  const r = s.rows[0];
  if (value && r.status === "ask") remember(r.sjh, value);
  run(i + 1);
}

chrome.runtime.onMessage.addListener((m, sender) => {
  if (m && m.type === "sjh-done" && sender.tab && sender.tab.id === st.tabId) next(m.step, m.value);
  if (m && m.type === "sjh-typed" && sender.tab && sender.tab.id === st.tabId) remember(m.sjh, m.value);
  // 칸이 켜지거나 새로 생김: 한 번 읽은 화면이고 앱이 채우는 중이 아니면 다시 읽는다
  if (m && m.type === "sjh-dom" && sender.tab && sender.tab.id === st.tabId && st.watch && !st.filling && !st.reading && !st.guiding && !st.held && !st.running) {
    say("새 칸이 생겼어요. 다시 읽어 올게요.");
    read();
  }
});

async function fill_all() {
  const rows = st.steps.filter((s) => s.who === "app").flatMap((s) => s.rows);
  if (!rows.length) return say("앱이 채울 칸이 없어요. 주황색 칸을 직접 해 주세요.");
  say(`앱이 ${rows.length}칸을 채우고 있어요. 멈추려면 화면을 아무 데나 누르세요.`);
  const { ok, miss: m0, picks, offs, held, why } = await fill_rows(rows);
  if (held.length) {
    st.steps = st.steps.filter((s) => s.who !== "app" || s.rows.some((r) => !held.includes(r)));
    st.steps.forEach((s) => { if (s.who === "app") { s.rows = s.rows.filter((r) => !held.includes(r)); s.done = true; } });
    return hold(0, held, why);
  }
  const miss = m0 + picks.length + offs.length;
  st.steps.forEach((s) => { if (s.who === "app") s.done = true; });
  for (const r of picks) st.steps.push({ who: "me", rows: [r] });
  for (const r of offs) st.steps.push({ who: "me", rows: [{ ...r, status: "ask", why: PICK.off(r.value) }] });
  draw();
  await api("/ext/filled", { pid: st.pid }).catch(() => {});
  return finish(false, `${ok}칸을 넣었어요.` + (miss ? ` ${miss}칸은 넣지 못했어요.` : ""));
}

// 다 넣은 뒤 화면을 한 번 더 읽어 아직 빈 칸을 센다. 앞 칸을 골라야 켜지던 칸(활용수준·사용기간)이 이제 켜졌으면
// 앱이 넣을 값이 있는 칸은 이어서 넣고(두 번까지), 값이 없는 칸은 「직접」으로 짚는다. 다 된 것처럼 끝내지 않는다
async function finish(guide, done = "") {
  st.round = (st.round || 0) + 1;
  await new Promise((ok) => setTimeout(ok, 800));
  let j;
  try { j = await scan_plan(); } catch (e) { st.round = 0; return say(done + " 화면을 다시 읽지 못했어요. 「이 화면 읽기」를 눌러 빈 칸을 확인해 주세요."); }
  // 입력 직후가 아니라 재조회까지 지난 뒤 검증된 방법만 기억한다.
  for (const fid of new Set(Object.values(st.frames))) {
    const tips = await call(fid, "tips").catch(() => null);
    if (tips) await tips_add(tips);
  }
  const pending = st.rows.filter((r) => r.status === "ready");
  if (pending.length && st.round <= 2 && !st.final) {
    build();
    say('아직 빈 칸 ' + pending.length + '개를 이어서 넣을게요.');
    if (guide) { st.guiding = true; return run(0); }
    return fill_all();
  }
  st.round = 0;
  // 재시도 후에도 비어 있는 자동 입력 칸은 직접 확인할 목록으로 옮긴다.
  for (const row of pending) {
    row.status = "ask";
    row.why = "자동 입력한 값이 남지 않았어요. 직접 확인해 주세요.";
  }
  build();
  const remaining = st.steps.flatMap((step) => step.rows);
  const need = remaining.filter((r) => r.required).length;
  if (!remaining.length) return say((done ? done + " " : "") + "확인할 수 있는 칸을 다 채웠어요. 「다음」·「제출」은 직접 눌러 주세요.");
  say(`직접 확인할 칸이 ${remaining.length}개 있어요${need ? `(필수 ${need}개)` : ""}. 주황색으로 짚은 칸을 확인해 주세요.`);
  if (st.final) return;   // 빈 칸을 한 번 짚어 줬으면 다시 돌지 않는다(넘긴 칸은 그대로 남겨 둠)
  st.final = true;
  const first = st.steps.findIndex((s) => s.who === "me");
  if (first >= 0) { st.guiding = true; run(first); }
}

function essays() {   // 가져온 자소서 문항을 앱 공고 화면에서 본다
  if (st.open) chrome.tabs.create({ url: APP + st.open });
}

// ---------------------------------------------------------------- 공고 사이트 바로 가기
// 누르면 새 탭으로 연다. 앱이 이 사이트들을 돌아다니며 모으지는 않는다(연 공고를 「공고로 저장」할 때만 읽음)
const SITES = [
  ["사람인", "https://www.saramin.co.kr"], ["잡코리아", "https://www.jobkorea.co.kr"], ["링커리어", "https://linkareer.com"],
  ["자소설닷컴", "https://jasoseol.com"], ["캐치", "https://www.catch.co.kr"], ["원티드", "https://www.wanted.co.kr"],
  ["잡플래닛", "https://www.jobplanet.co.kr"], ["인크루트", "https://www.incruit.com"], ["슈퍼루키", "https://www.superookie.com"],
  ["고용24", "https://www.work24.go.kr"], ["잡알리오", "https://job.alio.go.kr"], ["피플앤잡", "https://www.peoplenjob.com"],
];
// 합격 수기를 많이 보는 카페(동생이 직접 열어 한 건씩 저장)
const STORY_SITES = [["독금사 카페", "https://cafe.naver.com/dokkm"]];
function addSites(box, list) {
  for (const [name, url] of list) {
    const b = document.createElement("button");
    b.type = "button";
    b.textContent = name;
    b.title = url;
    b.onclick = () => chrome.tabs.create({ url });
    $(box).appendChild(b);
  }
}
addSites("sites", SITES);
addSites("story-sites", STORY_SITES);

// ---------------------------------------------------------------- 공고 저장
// 두 갈래: 「이 공고 저장하기」(앱이 알아서) · 「자소서 문항 더하기」(찾기 칸 + 저장한 공고 목록이 한 상자)
const save_st = { mode: "new", pid: null, postings: [] };
function save_list(postings) {
  save_st.postings = postings || [];
  if (save_st.pid && !save_st.postings.some((p) => p.id === save_st.pid)) save_st.pid = null;
  draw_list();
}
function draw_list() {
  const words = $("save-find").value.toLowerCase().split(/\s+/).filter(Boolean);
  const ul = $("save-list");
  ul.textContent = "";
  let shown = 0;
  for (const p of save_st.postings) {
    if (!words.every((w) => p.label.toLowerCase().includes(w))) continue;
    shown++;
    const li = document.createElement("li");
    li.className = "pick" + (p.id === save_st.pid ? " is-on" : "");
    li.setAttribute("role", "option");
    li.setAttribute("aria-selected", String(p.id === save_st.pid));
    li.tabIndex = 0;
    const t = document.createElement("span"); t.textContent = p.label;
    li.append(t);
    if (p.deadline) { const d = document.createElement("small"); d.textContent = "~" + p.deadline.slice(5); li.append(d); }
    li.onclick = () => { save_st.pid = save_st.pid === p.id ? null : p.id; draw_list(); };
    li.onkeydown = (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); li.click(); } };
    ul.append(li);
  }
  if (!shown) {
    const li = document.createElement("li");
    li.className = "pick is-empty";
    li.textContent = save_st.postings.length ? "찾는 공고가 없어요." : "저장한 공고가 아직 없어요. 먼저 「이 공고 저장하기」로 공고를 저장해 주세요.";
    ul.append(li);
  }
  save_ui();
}
function save_ui() {
  const add = save_st.mode === "add";
  for (const r of document.querySelectorAll('input[name="save-mode"]')) {
    r.checked = r.value === save_st.mode;
    r.closest(".mode").classList.toggle("is-on", r.checked);
  }
  $("save-pick").hidden = !add;
  const p = save_st.postings.find((x) => x.id === save_st.pid);
  $("save-chosen").textContent = p ? p.label : "아직 안 골랐어요";
  $("save-chosen").classList.toggle("is-none", !p);
  if (!$("save").classList.contains("is-busy")) {
    $("save").textContent = add ? "이 화면의 문항을 이 공고에 더하기" : "이 공고 저장하기";
    $("save").disabled = add && !p;
  }
}
function save_mode(m) { save_st.mode = m; save_ui(); if (m === "add") $("save-find").focus(); }
for (const r of document.querySelectorAll('input[name="save-mode"]')) r.addEventListener("change", () => save_mode(r.value));
$("save-find").addEventListener("input", draw_list);

// as_posting: 앱이 문항 화면으로 봤지만 동생이 「공고로 저장」을 고른 때. 칸은 보지 않고 공고로 저장한다
async function save(as_posting = false) {
  const out = $("save-msg");
  const add = save_st.mode === "add";
  if (add && !save_st.pid) return;
  const stop = busy($("save"), add ? "문항을 더하는 중" : "저장하는 중", out,
    add ? "화면의 자소서 문항을 읽고 있어요." : "보고 있는 공고를 읽고 요건을 정리하고 있어요. 보통 20초~1분 걸려요.");
  try {
    const res = await chrome.scripting.executeScript({
      target: { tabId: st.tabId, allFrames: true },
      // 공고 본문이 이미지인 채용 사이트가 많아서, 화면에 보이는 큰 이미지 주소도 같이 보낸다(앱이 글자 인식)
      func: () => [document.title || "", document.body ? document.body.innerText : "",
        [...document.images].filter((i) => i.naturalWidth >= 400 && i.naturalHeight >= 150 && i.getBoundingClientRect().width >= 300
          && !/(logo|icon|btn|sprite|banner_s)/i.test(i.currentSrc || i.src)).map((i) => i.currentSrc || i.src)] });
    let title = "", text = "", images = [];
    for (const fr of res) {
      const [t, body, imgs] = fr.result || ["", "", []];
      if (fr.frameId === 0) title = t;
      const b = (body || "").trim();
      if (b && !text.includes(b)) text += (text ? "\n\n" : "") + b;
      for (const u of imgs || []) if (!images.includes(u)) images.push(u);
    }
    if (images.length && !add) out.textContent = `공고 글과 이미지 ${Math.min(images.length, 6)}장을 읽고 요건을 정리하고 있어요. 1분쯤 걸릴 수 있어요.`;
    // 칸도 읽어 보낸다: 자소서 문항 칸이 있는 지원서 화면이면 앱이 새 공고 대신 저장해 둔 공고에 문항을 더한다
    let fields = [];
    try {
      await inject();
      for (const fr of await call_all("scan", "s")) fields.push(...(fr.result || []));
    } catch (e) { fields = []; }
    // 「이 공고 저장하기」는 앱이 알아서(문항 화면이면 맞는 공고에), 「문항 더하기」는 고른 공고에만
    const picked = as_posting ? "new" : add ? save_st.pid : null;
    const last = (await chrome.storage.local.get("last_pid")).last_pid || null;
    const j = await api("/ext/posting", { url: st.url, title, text, images, fields, pid: picked, last });
    // 고른 공고는 이번 한 번만. 다음 화면에서 남아 있다가 엉뚱한 공고에 들어가지 않게 처음 모양으로 돌린다
    save_st.pid = null; save_st.mode = "new"; $("save-find").value = "";
    if (j.pid) {
      await chrome.storage.local.set({ last_pid: j.pid });   // 다른 사이트(지원 사이트)에서 문항을 더할 때 이 공고로
      if (!j.essays) remember_pid(j.pid);
    }
    out.textContent = j.msg + " ";
    const a = document.createElement("button");
    a.className = "link"; a.textContent = "앱에서 보기";
    a.onclick = () => chrome.tabs.create({ url: APP + j.open });
    out.append(a);
    hello();
  } catch (e) {
    out.textContent = /Cannot access|cannot be scripted/i.test(String(e.message)) ? "이 탭은 읽을 수 없어요. 공고 탭에서 눌러 주세요." : e.message;
    // 어느 공고인지 모르면 「자소서 문항 더하기」로 바꿔 공고를 고르게 하고, 공고 화면이면 공고로 저장할 길도 둔다
    if (e.pick) {
      stop(); save_mode("add");
      const b = document.createElement("button");
      b.className = "link"; b.textContent = "공고로 저장";
      b.onclick = () => { save_mode("new"); save(true); };
      out.append(" ", b);
    }
  } finally { stop(); draw_list(); }
}

// ---------------------------------------------------------------- 합격 수기 저장(F-30)
// 동생이 연 글 한 건만. 첨부는 동생 크롬 로그인 그대로 받는다: 패널에서 먼저, 안 되면 그 글이 있는 프레임 안에서
const ATT_RE = /\.(pdf|hwpx?|docx?|png|jpe?g)(\?|#|$)/i;
const ATT_WORD = /(첨부|다운로드|download|attach|FileDownload|fileDown)/i;
const MAX_ATT = 6, MAX_ATT_BYTES = 20 * 1024 * 1024;

function b64(buf) {
  return new Promise((ok) => {
    const r = new FileReader();
    r.onload = () => ok(String(r.result).split(",", 2)[1] || "");
    r.readAsDataURL(new Blob([buf]));
  });
}

async function grab(url, frameId) {
  try {   // 패널(확장)에서: 호스트 권한이 있어 다른 주소 첨부도 받는다
    const r = await fetch(url, { credentials: "include" });
    const ct = r.headers.get("content-type") || "";
    if (r.ok && !/text\/html/i.test(ct)) {
      const buf = await r.arrayBuffer();
      if (buf.byteLength && buf.byteLength <= MAX_ATT_BYTES) return b64(buf);
    }
  } catch (e) { /* 아래에서 한 번 더 */ }
  try {   // 그 글의 프레임 안에서(같은 사이트 첨부)
    const [res] = await chrome.scripting.executeScript({
      target: { tabId: st.tabId, frameIds: [frameId] },
      func: async (u, max) => {
        const r = await fetch(u, { credentials: "include" });
        if (!r.ok || /text\/html/i.test(r.headers.get("content-type") || "")) return "";
        const blob = await r.blob();
        if (!blob.size || blob.size > max) return "";
        return await new Promise((ok) => { const f = new FileReader(); f.onload = () => ok(String(f.result).split(",", 2)[1] || ""); f.readAsDataURL(blob); });
      },
      args: [url, MAX_ATT_BYTES] });
    return res && res.result || "";
  } catch (e) { return ""; }
}

async function story() {
  const out = $("story-msg");
  const stop = busy($("story"), "저장하는 중", out, "글과 첨부를 읽고 있어요. 첨부가 크면 1분쯤 걸려요.");
  try {
    let res = null;
    try {
      res = await chrome.scripting.executeScript({
        target: { tabId: st.tabId, allFrames: true },
        func: (re, word) => {
          const RE = new RegExp(re, "i"), WORD = new RegExp(word, "i");
          // 카페·블로그 본문 칸이 있으면 그것만(메뉴·댓글 빼고), 없으면 화면 전체
          const pick = document.querySelector(".se-main-container, .article_viewer, .ContentRenderer, #postViewArea, .post-view, #tbody, article");
          const root = pick || document.body;
          const big = [...(root ? root.querySelectorAll("img") : [])].filter((i) => i.naturalWidth >= 400 && i.naturalHeight >= 150);
          const imgs = big.map((i) => i.currentSrc || i.src);
          // 이미지 자리에 잠깐 ⟦IMG:k⟧ 표시를 넣고 글을 읽은 뒤 바로 뺀다(앱이 그 자리에 이미지 글자를 넣게)
          const marks = big.map((el, k) => { const t = document.createTextNode(`\n⟦IMG:${k}⟧\n`); el.parentNode.insertBefore(t, el); return t; });
          let text = "";
          try { text = root ? root.innerText : ""; } finally { for (const t of marks) t.remove(); }
          const att = [...document.querySelectorAll("a[href]")].filter((a) => /^https?:/.test(a.href)
            && (RE.test(a.href) || WORD.test((a.textContent || "") + " " + a.className + " " + a.href)))
            .map((a) => ({ url: a.href, name: (a.textContent || "").trim().replace(/\s+/g, " ").slice(0, 80) || decodeURIComponent(a.href.split("/").pop().split("?")[0]) }));
          return { title: document.title || "", text, picked: !!pick, imgs, att };
        },
        args: [ATT_RE.source, ATT_WORD.source] });
    } catch (e) { res = null; }
    // PDF 가 탭에 열려 있으면(크롬 PDF 보기는 읽을 수 없음) 그 파일을 받아 방금 저장한 수기에 붙인다
    if (!res || /\.pdf(\?|#|$)/i.test(st.url)) {
      const data = await grab(st.url, 0);
      if (!data) throw new Error("이 탭은 읽을 수 없어요. 수기 글이나 첨부 PDF 가 열린 탭에서 눌러 주세요.");
      const name = decodeURIComponent(st.url.split("/").pop().split("?")[0]) || "첨부.pdf";
      const j = await api("/ext/story", { append: true, files: [{ name, data }] });
      return done(out, j);
    }
    let title = "", text = "", images = [], att = [], best = -1, bestImgs = [];
    for (const fr of res) {
      const r = fr.result;
      if (!r) continue;
      if (fr.frameId === 0) title = r.title;
      const score = (r.picked ? 1e6 : 0) + (r.text || "").length;   // 본문 칸을 찾은 프레임 > 글이 가장 긴 프레임
      if (score > best) { best = score; text = (r.text || "").trim(); bestImgs = r.imgs || []; if (r.picked && r.title) title = title || r.title; }
      for (const u of r.imgs || []) if (!images.includes(u)) images.push(u);
      for (const a of r.att || []) if (!att.some((x) => x.url === a.url)) att.push({ ...a, frameId: fr.frameId });
    }
    // 그 프레임의 이미지 번호 → 보내는 이미지 목록 번호(못 보내는 이미지 자리는 지움)
    text = text.replace(/⟦IMG:(\d+)⟧/g, (m, k) => { const g = images.indexOf(bestImgs[+k]); return g >= 0 && g < 12 ? `⟦IMG:${g}⟧` : ""; });
    const files = [];
    let failed = 0;
    for (const a of att.slice(0, MAX_ATT)) {
      out.textContent = `첨부 ${files.length + failed + 1}/${Math.min(att.length, MAX_ATT)}개를 받고 있어요.`;
      const data = await grab(a.url, a.frameId);
      if (data) files.push({ name: a.name, data }); else failed++;
    }
    out.textContent = "앱이 글과 첨부를 읽고 있어요.";
    const j = await api("/ext/story", { url: st.url, title, text, images: images.slice(0, 12), files, failed });
    done(out, j);
  } catch (e) {
    out.textContent = e.message;
  } finally { stop(); }
}

function done(out, j) {
  out.textContent = j.msg + " ";
  const a = document.createElement("button");
  a.className = "link"; a.textContent = "앱에서 보기";
  a.onclick = () => chrome.tabs.create({ url: APP + j.open });
  out.append(a);
}

// ---------------------------------------------------------------- 버튼
$("read").onclick = () => read();
const unhold = () => { st.held = false; for (const s of st.steps) if (s.who === "hold") { s.who = "app"; s.done = false; } };
$("go").onclick = () => { unhold(); st.round = 0; st.final = false; st.guiding = true; st.steps.forEach((s) => (s.done = false)); run(0); };
$("all").onclick = () => { unhold(); st.round = 0; st.final = false; fill_all(); };
$("essays").onclick = () => essays();
// 「이 화면 구조 보내기」: 모든 프레임의 값 뺀 뼈대를 앱 데이터 폴더에 남긴다(이 PC 앱에만 보냄)
$("skeleton").onclick = async () => {
  const b = $("skeleton");
  b.disabled = true;
  try {
    await inject();
    const frames = (await call_all("skeleton").catch(() => [])).map((f) => f && f.result).filter(Boolean);
    const j = await api("/ext/skeleton", { frames });
    say(j.msg);
  } catch (e) { say(e.message); }
  finally { b.disabled = false; }
};
$("save").onclick = () => save();
$("story").onclick = () => story();
$("retry").onclick = () => hello();
window.addEventListener("focus", () => hello());   // 앱에서 밝기를 바꾸고 돌아오면 따라간다
$("posting").onchange = (e) => { st.pid = e.target.value ? Number(e.target.value) : null; if (st.pid) remember_pid(st.pid); reset(); };
for (const b of document.querySelectorAll(".seg__btn")) b.onclick = () => {
  for (const x of document.querySelectorAll(".seg__btn")) x.classList.toggle("is-on", x === b);
  $("pane-apply").hidden = b.dataset.pane !== "apply";
  $("pane-save").hidden = b.dataset.pane !== "save";
  $("pane-story").hidden = b.dataset.pane !== "story";
};

current().then(follow);
