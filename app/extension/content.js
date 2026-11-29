// 증권사 취업 도우미 · 화면에 붙는 스크립트(모든 프레임). 사이트마다 맞추지 않고 화면 구조(HTML)에서 칸을 읽는다.
// 지키는 것: 비밀번호 칸은 자리만 세고 값은 읽지 않는다. 비밀번호·체크(동의)·파일 칸은 앱이 절대 넣지 않는다.
// 제출·다음·임시 저장 버튼은 누르지 않는다.
(() => {
if (window.__sjh) return;
const S = (window.__sjh = {});
const BLUE = "#3182f6", ORANGE = "#ff8a00";

S.scan = (base) => {
  const prefix = base + Math.random().toString(36).slice(2, 6) + "_";

  const txt = (s) => (s || "").replace(/\s+/g, " ").trim();
  const shown = (el) => {
    const r = el.getBoundingClientRect(), s = getComputedStyle(el);
    return (r.width > 0 || r.height > 0) && s.visibility !== "hidden" && s.display !== "none";
  };
  // 칸 주변 글에서 이름표 찾기: 표의 왼쪽 칸 → 표 머리글 → 앞 형제 → 부모 글 → placeholder
  const around = (el) => {
    const cell = el.closest("td,th");
    if (cell) {
      let p = cell.previousElementSibling;
      while (p) { const t = txt(p.innerText); if (t) return t; p = p.previousElementSibling; }
      const row = cell.parentElement, table = cell.closest("table");
      if (table && row) {
        const idx = [...row.children].indexOf(cell);
        const head = table.querySelector("thead tr") || table.rows[0];
        if (head && head !== row && head.children[idx]) { const t = txt(head.children[idx].innerText); if (t) return t; }
      }
    }
    const fs = el.closest("fieldset");
    let node = el;
    for (let i = 0; i < 3 && node; i++) {
      let p = node.previousElementSibling;
      while (p) {
        if (!p.matches("input,select,textarea,button")) {
          const t = txt(p.innerText);
          if (t && t.length <= 300) return t;
        }
        p = p.previousElementSibling;
      }
      node = node.parentElement;
      if (node === fs) break;
    }
    if (fs) { const lg = fs.querySelector("legend"); if (lg && txt(lg.innerText)) return txt(lg.innerText); }
    return txt(el.getAttribute("placeholder") || el.getAttribute("title") || "");
  };
  const own = (el) => {
    if (el.labels && el.labels.length) { const t = txt([...el.labels].map((l) => l.innerText).join(" ")); if (t) return t; }
    if (el.getAttribute("aria-label")) return txt(el.getAttribute("aria-label"));
    const by = el.getAttribute("aria-labelledby");
    if (by) { const t = txt(by.split(/\s+/).map((i) => (document.getElementById(i) || {}).innerText || "").join(" ")); if (t) return t; }
    return "";
  };
  // 칸이 속한 묶음 이름. 「고등학교 > 재학기간」처럼 큰 제목까지 이어 붙인다(고등학교·대학교 칸을 가르려고)
  const H = "h1,h2,h3,h4,h5,h6,legend,caption";
  const level = (h) => (/^H(\d)$/.exec(h.tagName) || [0, 7])[1] * 1;
  const section = (el) => {
    const found = [];
    let want = 9, node = el;
    for (let i = 0; i < 14 && node && found.length < 3; i++) {
      let p = node.previousElementSibling;
      while (p && found.length < 3) {
        const hs = p.matches(H) ? [p] : (p.querySelectorAll ? [...p.querySelectorAll(H)] : []);
        const h = hs[hs.length - 1];   // 그 덩어리 안 마지막 제목이 가장 가깝다
        if (h && txt(h.innerText) && level(h) < want) { found.unshift(txt(h.innerText).slice(0, 30)); want = level(h); }
        if (want <= 1) break;
        p = p.previousElementSibling;
      }
      node = node.parentElement;
      if (node && node.tagName === "TABLE" && node.caption && !found.length) found.unshift(txt(node.caption.innerText).slice(0, 30));
    }
    return found.join(" > ");
  };
  // 달력 칸이 받는 날짜 모양(YM = 2019.03, YMD = 2019.03.02). 이 사이트들은 data-* 에 적어 둔다
  const datefmt = (el) => {
    const a = [...el.attributes].filter((x) => /date|format/i.test(x.name)).map((x) => x.value).join(" ");
    return /\bYMD\b|yy.?mm.?dd/i.test(a) ? "YMD" : /\bYM\b|yy.?mm\b/i.test(a) ? "YM" : "";
  };
  const out = [], radios = {};
  let n = 0;
  for (const el of document.querySelectorAll("input, textarea, select")) {
    const type = (el.tagName === "INPUT" ? (el.type || "text") : el.tagName).toLowerCase();
    if (["hidden", "submit", "button", "reset", "image"].includes(type)) continue;
    // 비밀번호 칸은 「직접 입력」으로 보여 주려고 자리만 센다. 값은 읽지 않는다.
    if (el.disabled || el.readOnly) continue;
    if (type !== "radio" && type !== "checkbox" && !shown(el)) continue;
    if (type === "radio" && el.name && radios[el.name]) {
      radios[el.name].options.push(own(el) || el.value);
      el.setAttribute("data-sjh", radios[el.name].sjh);
      continue;
    }
    const sjh = prefix + "s" + (n++);
    el.setAttribute("data-sjh", sjh);
    const f = {
      sjh, tag: el.tagName.toLowerCase(), type, name: el.name || el.id || "",
      label: (type === "radio" ? around(el) : (own(el) || around(el))).slice(0, 300),
      ph: txt(el.getAttribute("placeholder") || ""), fmt: datefmt(el),
      section: section(el), maxlength: el.maxLength > 0 ? el.maxLength : null,
      required: !!el.required || el.getAttribute("aria-required") === "true",
      value: type === "password" || type === "radio" ? "" : type === "checkbox" ? (el.checked ? "체크함" : "") : (el.value || ""),
      options: [],
    };
    if (el.tagName === "SELECT") {
      f.options = [...el.options].map((o) => txt(o.text)).filter(Boolean);
      const sel = el.options[el.selectedIndex];
      f.value = sel && sel.index > 0 ? txt(sel.text) : "";
    }
    if (type === "radio") { f.options = [own(el) || el.value]; if (el.name) radios[el.name] = f; }
    out.push(f);
  }
  return out;

};

S.fill = (items) => {

  const norm = (s) => (s || "").replace(/[\s\-.()·,\/]/g, "").toLowerCase();
  const res = {};
  for (const it of items) {
    const els = document.querySelectorAll(`[data-sjh="${it.sjh}"]`);
    if (!els.length) continue;
    const el = els[0], type = (el.type || "").toLowerCase(), v = norm(it.value);
    if (type === "password" || type === "checkbox" || type === "file") continue;   // 앱은 절대 넣지 않는다
    try {
      if (el.tagName === "SELECT") {
        const opts = [...el.options];
        const o = opts.find((o) => norm(o.text) === v) || opts.find((o) => norm(o.value) === v)
          || opts.find((o) => o.index > 0 && v && norm(o.text) && (norm(o.text).includes(v) || v.includes(norm(o.text))));
        if (!o) { res[it.sjh] = "nomatch"; continue; }
        el.value = o.value;
        el.dispatchEvent(new Event("input", { bubbles: true }));
        el.dispatchEvent(new Event("change", { bubbles: true }));
        res[it.sjh] = "ok";
        continue;
      }
      if (type === "radio") {
        const hit = [...els].find((r) => { const l = norm((r.labels && r.labels[0] && r.labels[0].innerText) || r.value); return l === v || (v && l && (l.includes(v) || v.includes(l))); });
        if (!hit) { res[it.sjh] = "nomatch"; continue; }
        hit.click();
        res[it.sjh] = "ok";
        continue;
      }
      const proto = el.tagName === "TEXTAREA" ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
      el.focus();
      Object.getOwnPropertyDescriptor(proto, "value").set.call(el, it.value);
      el.dispatchEvent(new Event("input", { bubbles: true }));
      el.dispatchEvent(new Event("change", { bubbles: true }));
      el.blur();
      res[it.sjh] = el.value === it.value ? "ok" : "cut";
    } catch (e) { res[it.sjh] = "error"; }
  }
  return res;

};

// ---------------------------------------------------------------- 길잡이: 커서·강조·말풍선
const els = (sjh) => [...document.querySelectorAll(`[data-sjh="${sjh}"]`)];
const marked = new Map();      // el → 원래 outline
let layer = null, cursor = null, ring = null, bubble = null, target = null, raf = 0, stopWait = null;

const ensure = () => {
  if (layer && document.documentElement.contains(layer)) return;
  layer = document.createElement("div");
  layer.setAttribute("data-sjh-layer", "");
  layer.style.cssText = "position:fixed;inset:0;pointer-events:none;z-index:2147483647;";
  cursor = document.createElement("div");
  cursor.innerHTML = '<svg width="26" height="26" viewBox="0 0 24 24"><path d="M4 2l15 9.5-6.6 1.3L16 20l-2.8 1.3-3.6-7.3L4 18.5z" fill="#191f28" stroke="#fff" stroke-width="1.5"/></svg>';
  cursor.style.cssText = "position:fixed;left:-40px;top:-40px;transition:left .35s ease,top .35s ease;filter:drop-shadow(0 2px 4px rgba(0,0,0,.25));";
  ring = document.createElement("div");
  ring.style.cssText = "position:fixed;display:none;border-radius:10px;box-shadow:0 0 0 4px rgba(255,138,0,.35);border:2px solid " + ORANGE + ";transition:all .2s;";
  bubble = document.createElement("div");
  bubble.style.cssText = "position:fixed;display:none;max-width:280px;padding:10px 12px;border-radius:12px;background:#191f28;color:#fff;font:600 13px/1.45 -apple-system,'Apple SD Gothic Neo','Malgun Gothic',sans-serif;box-shadow:0 6px 20px rgba(0,0,0,.2);";
  layer.append(ring, bubble, cursor);
  document.documentElement.appendChild(layer);
};

const place = () => {
  if (!target || !document.documentElement.contains(target)) return;
  const r = (target.type === "checkbox" || target.type === "radio") && target.closest("label")
    ? target.closest("label").getBoundingClientRect() : target.getBoundingClientRect();
  Object.assign(ring.style, { left: r.left - 6 + "px", top: r.top - 6 + "px", width: r.width + 12 + "px", height: r.height + 12 + "px" });
  const below = r.bottom + 70 < innerHeight;
  Object.assign(bubble.style, { left: Math.max(8, Math.min(r.left, innerWidth - 300)) + "px", top: (below ? r.bottom + 12 : Math.max(8, r.top - 64)) + "px" });
  raf = requestAnimationFrame(place);
};

const moveCursor = (el) => new Promise((ok) => {
  ensure();
  const r = el.getBoundingClientRect();
  cursor.style.left = r.left + Math.min(24, r.width / 2) + "px";
  cursor.style.top = r.top + r.height / 2 + "px";
  setTimeout(ok, 380);
});

const send = (msg) => { try { if (typeof chrome !== "undefined" && chrome.runtime && chrome.runtime.sendMessage) chrome.runtime.sendMessage(msg, () => void chrome.runtime.lastError); } catch (e) {} };

// 칸마다 색 테두리: 파랑 = 앱이 채움, 주황 = 직접
S.mark = (list) => {
  for (const [sjh, who] of list) for (const el of els(sjh)) {
    if (!marked.has(el)) marked.set(el, [el.style.outline, el.style.outlineOffset]);
    el.style.outline = "2px solid " + (who === "app" ? BLUE : ORANGE);
    el.style.outlineOffset = "2px";
  }
  return true;
};

const unwait = () => { if (stopWait) { stopWait(); stopWait = null; } };

S.clear = () => {
  unwait();
  cancelAnimationFrame(raf);
  target = null;
  for (const [el, [o, off]] of marked) { el.style.outline = o; el.style.outlineOffset = off; }
  marked.clear();
  if (layer) layer.remove();
  layer = null;
  return true;
};

// 직접 할 칸: 화면 가운데로 옮기고 짚은 뒤, 동생이 채우면 패널에 알린다.
// 비밀번호는 「채웠다」만 알리고 값은 보내지 않는다. 체크는 눌렸는지만.
S.point = (sjh, msg, step, remember) => {
  unwait();
  const group = els(sjh);
  const el = group[0];
  if (!el) return false;
  ensure();
  el.scrollIntoView({ block: "center", behavior: "smooth" });
  target = el;
  ring.style.display = "block";
  bubble.style.display = "block";
  bubble.textContent = msg;
  cancelAnimationFrame(raf);
  raf = requestAnimationFrame(place);
  setTimeout(() => moveCursor(el), 350);
  const type = (el.type || "").toLowerCase();
  const done = () => {
    if (type === "checkbox") return el.checked;
    if (type === "radio") return group.some((r) => r.checked);
    if (el.tagName === "SELECT") return el.selectedIndex > 0;
    return (el.value || "").trim().length > 0;
  };
  const on = () => {
    if (!done()) return;
    let value = "";
    if (remember && type !== "password" && type !== "file") {
      if (type === "radio") { const r = group.find((x) => x.checked); value = (r && ((r.labels && r.labels[0] && r.labels[0].innerText) || r.value)) || ""; }
      else if (el.tagName === "SELECT") value = el.options[el.selectedIndex].text;
      else value = el.value;
    }
    unwait();
    send({ type: "sjh-done", sjh, step, value: (value || "").trim() });
  };
  const evs = type === "checkbox" || type === "radio" || el.tagName === "SELECT" || type === "file" ? ["change"] : ["change", "blur"];
  for (const g of group) for (const e of evs) g.addEventListener(e, on);
  stopWait = () => { for (const g of group) for (const e of evs) g.removeEventListener(e, on); };
  return true;
};

// 앱이 채울 칸: 커서를 옮기며 하나씩 넣는다.
S.fillSteps = async (items) => {
  ensure();
  ring.style.display = "none";
  bubble.style.display = "none";
  target = null;
  const res = {};
  for (const it of items) {
    const el = els(it.sjh)[0];
    if (!el) continue;
    el.scrollIntoView({ block: "center" });
    await moveCursor(el);
    Object.assign(res, S.fill([it]));
    S.mark([[it.sjh, "app"]]);
  }
  return res;
};

S.text = () => [document.title || "", document.body ? document.body.innerText : ""];
})();
