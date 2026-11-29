"""지원서 화면에서 돌리는 스크립트. 사이트마다 맞추지 않고 화면 구조(HTML)에서 칸을 읽는다."""

SCAN = r"""
(prefix) => {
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
  const section = (el) => {
    let node = el;
    for (let i = 0; i < 10 && node; i++) {
      let p = node.previousElementSibling;
      while (p) {
        const h = p.matches("h1,h2,h3,h4,h5,h6,legend,caption") ? p : p.querySelector && p.querySelector("h1,h2,h3,h4,h5,h6,legend,caption");
        if (h && txt(h.innerText)) return txt(h.innerText).slice(0, 40);
        p = p.previousElementSibling;
      }
      node = node.parentElement;
      if (node && node.tagName === "TABLE" && node.caption) return txt(node.caption.innerText).slice(0, 40);
    }
    return "";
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
}
"""

FILL = r"""
(items) => {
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
}
"""
