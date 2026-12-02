// 기업 분석 차트(인터넷 없이 SVG 로 그림). 데이터는 <script id="rdata">(fin.collect 결과).
// 차트에 마우스를 올리면 그 칸(연도·분기·줄)의 숫자를 모두 말풍선(.rtip)으로 보여 준다. 색은 앱 토큰(파랑 = 이 회사·성과, 주황 = 부채·주의, 회색 = 나머지).
(function () {
  const raw = document.getElementById("rdata");
  const root = document.getElementById("rdash");
  if (!raw || !root) return;
  const F = JSON.parse(raw.textContent || "{}");
  const NS = "http://www.w3.org/2000/svg";
  const st = { mode: "y", span: 5, range: "1y" };

  const money = (v) => {
    if (v === null || v === undefined) return "-";
    const a = Math.abs(v);
    if (a >= 1e12) return (v / 1e12).toFixed(1) + "조";
    if (a >= 1e8) return Math.round(v / 1e8).toLocaleString() + "억";
    if (a >= 1e4) return Math.round(v / 1e4).toLocaleString() + "만";
    return v.toLocaleString();
  };
  const pct = (a, b) => (a === null || a === undefined || !b ? null : Math.round((a / b) * 1000) / 10);
  const el = (tag, attrs, parent) => {
    const e = document.createElementNS(NS, tag);
    for (const k in attrs || {}) e.setAttribute(k, attrs[k]);
    if (parent) parent.appendChild(e);
    return e;
  };
  const tip = (e) => e;
  // 떠 있는 말풍선 하나를 모든 차트가 같이 쓴다. data-tip 이 있는 칸에 올리면 보임
  const bub = document.createElement("div");
  bub.className = "rtip"; bub.hidden = true;
  document.body.appendChild(bub);
  const showTip = (ev, lines) => {
    bub.innerHTML = "";
    lines.forEach((t, k) => { const d = document.createElement(k ? "div" : "b"); d.textContent = t; bub.appendChild(d); });
    bub.hidden = false;
    const r = bub.getBoundingClientRect();
    let x = ev.clientX + 14, y = ev.clientY + 14;
    if (x + r.width > window.innerWidth - 8) x = ev.clientX - r.width - 14;
    if (y + r.height > window.innerHeight - 8) y = ev.clientY - r.height - 14;
    bub.style.left = x + "px"; bub.style.top = y + "px";
  };
  const hideTip = () => { bub.hidden = true; };
  // 칸 하나에 말풍선 줄들을 단다(투명 사각형, 맨 위에 그려 마우스를 받음)
  const hover = (svg, box, lines, mark) => {
    const r = el("rect", { x: box[0], y: box[1], width: Math.max(box[2], 1), height: Math.max(box[3], 1), class: "rhit" }, svg);
    r.addEventListener("mousemove", (ev) => { showTip(ev, lines); if (mark) mark(true); });
    r.addEventListener("mouseleave", () => { hideTip(); if (mark) mark(false); });
    return r;
  };

  function frame(box, h) {
    box.innerHTML = "";
    const w = Math.max(box.clientWidth || 320, 240);
    const svg = el("svg", { viewBox: `0 0 ${w} ${h}`, width: "100%", height: h, class: "rsvg", role: "img" }, box);
    return { svg, w, h };
  }

  function legend(box, items) {
    const p = document.createElement("p");
    p.className = "rleg";
    for (const [name, cls] of items) {
      const s = document.createElement("span");
      s.className = "rleg__i " + cls;
      s.textContent = name;
      p.appendChild(s);
    }
    box.appendChild(p);
  }

  // 막대(묶음·쌓기) + 오른쪽 축 선 하나. series: [{name, vals, cls}], line: {name, vals, unit}
  function barLine(box, labels, series, opt = {}) {
    if (!labels.length) { box.innerHTML = '<p class="muted small">자료가 없어요.</p>'; return; }
    const { svg, w, h } = frame(box, opt.h || 220);
    const L = 44, R = opt.line ? 40 : 8, T = 12, B = 26, pw = w - L - R, ph = h - T - B;
    const fmt = opt.fmt || money;
    let lo = 0, hi = 0;
    labels.forEach((_, i) => {
      if (opt.stack) {
        let pos = 0, neg = 0;
        series.forEach((s) => { const v = s.vals[i] || 0; v >= 0 ? (pos += v) : (neg += v); });
        hi = Math.max(hi, pos); lo = Math.min(lo, neg);
      } else series.forEach((s) => { const v = s.vals[i]; if (v != null) { hi = Math.max(hi, v); lo = Math.min(lo, v); } });
    });
    if (hi === lo) hi = lo + 1;
    const y = (v) => T + ph - ((v - lo) / (hi - lo)) * ph;
    for (let k = 0; k <= 3; k++) {   // 가로 눈금
      const v = lo + ((hi - lo) * k) / 3;
      el("line", { x1: L, x2: L + pw, y1: y(v), y2: y(v), class: "rgrid-l" }, svg);
      el("text", { x: L - 6, y: y(v) + 4, class: "rax", "text-anchor": "end" }, svg).textContent = fmt(Math.round(v));
    }
    const slot = pw / labels.length, gw = Math.min(slot * 0.7, 56);
    const n = opt.stack ? 1 : series.length, bw = gw / n;
    const slotBars = labels.map(() => []);
    labels.forEach((lab, i) => {
      const x0 = L + slot * i + (slot - gw) / 2;
      let pos = 0, neg = 0;
      series.forEach((s, j) => {
        const v = s.vals[i];
        if (v === null || v === undefined) return;
        let top, bot;
        if (opt.stack) {
          if (v >= 0) { bot = pos; pos += v; top = pos; } else { top = neg; neg += v; bot = neg; }
        } else { top = Math.max(v, 0); bot = Math.min(v, 0); }
        const bx = opt.stack ? x0 : x0 + bw * j;
        const r = el("rect", { x: bx + 1, y: y(top), width: Math.max(bw - 2, 2), height: Math.max(y(bot) - y(top), 1), class: "rbar " + s.cls + (v < 0 ? " is-neg" : "") }, svg);
        slotBars[i].push(r);
      });
      const every = Math.ceil(labels.length / 8);
      if (i % every === 0 || i === labels.length - 1)
        el("text", { x: L + slot * i + slot / 2, y: h - 8, class: "rax", "text-anchor": "middle" }, svg).textContent = lab;
    });
    if (opt.line) {
      const vs = opt.line.vals.filter((v) => v !== null && v !== undefined);
      if (vs.length) {
        let a = Math.min(...vs, 0), b = Math.max(...vs);
        if (a === b) b = a + 1;
        const ly = (v) => T + ph - ((v - a) / (b - a)) * ph;
        const pts = [];
        opt.line.vals.forEach((v, i) => { if (v !== null && v !== undefined) pts.push([L + slot * i + slot / 2, ly(v), v, i]); });
        el("path", { d: pts.map((q, k) => (k ? "L" : "M") + q[0] + " " + q[1]).join(""), class: "rline" }, svg);
        pts.forEach((q) => tip(el("circle", { cx: q[0], cy: q[1], r: 3.5, class: "rdot" }, svg), `${labels[q[3]]} ${opt.line.name} ${q[2]}${opt.line.unit}`));
        el("text", { x: L + pw + 6, y: ly(b) + 4, class: "rax" }, svg).textContent = Math.round(b) + opt.line.unit;
        el("text", { x: L + pw + 6, y: ly(a) + 4, class: "rax" }, svg).textContent = Math.round(a) + opt.line.unit;
      }
    }
    // 연도(분기) 칸마다 말풍선: 그 칸의 모든 막대 값 + 선 값
    labels.forEach((lab, i) => {
      const lines = [lab.replace(/^'/, "20")];
      series.forEach((s) => { const v = s.vals[i]; if (v !== null && v !== undefined) lines.push(`${s.name} ${fmt(v)}`); });
      if (opt.line) { const v = opt.line.vals[i]; if (v !== null && v !== undefined) lines.push(`${opt.line.name} ${v}${opt.line.unit}`); }
      if (lines.length > 1)
        hover(svg, [L + slot * i, T, slot, ph], lines, (on) => slotBars[i].forEach((b) => b.classList.toggle("is-hot", on)));
    });
    legend(box, series.map((s) => [s.name, s.cls]).concat(opt.line ? [[opt.line.name, "is-line"]] : []));
  }

  // 가로 막대. rows: [{label, value, text, cls}]
  function hbar(box, rows, opt = {}) {
    if (!rows.length) { box.innerHTML = '<p class="muted small">자료가 없어요.</p>'; return; }
    const rh = 26, { svg, w } = frame(box, rows.length * rh + 6);
    const L = Math.min(130, w * 0.38), R = 64, pw = w - L - R;
    const mx = Math.max(...rows.map((r) => Math.abs(r.value || 0)), 1e-9);
    rows.forEach((r, i) => {
      const yy = 4 + i * rh;
      el("text", { x: L - 8, y: yy + 15, class: "rax rax--lab", "text-anchor": "end" }, svg).textContent = r.label.length > 12 ? r.label.slice(0, 11) + "…" : r.label;
      const bw = (Math.abs(r.value || 0) / mx) * pw;
      const bar = el("rect", { x: L, y: yy + 3, width: Math.max(bw, 1), height: rh - 10, class: "rbar " + (r.cls || "is-gray") + ((r.value || 0) < 0 ? " is-neg" : "") }, svg);
      el("text", { x: L + bw + 6, y: yy + 15, class: "rax rax--val" }, svg).textContent = r.text;
      hover(svg, [0, yy, w, rh], [r.label, r.text], (on) => bar.classList.toggle("is-hot", on));
    });
    if (opt.note) { const p = document.createElement("p"); p.className = "rleg muted"; p.textContent = opt.note; box.appendChild(p); }
  }

  // 주가 선
  function priceLine(box, pts) {
    if (pts.length < 2) { box.innerHTML = '<p class="muted small">이 기간 주가가 없어요.</p>'; return; }
    const { svg, w, h } = frame(box, 220);
    const L = 56, R = 10, T = 12, B = 26, pw = w - L - R, ph = h - T - B;
    const vs = pts.map((p) => p[1]);
    let lo = Math.min(...vs), hi = Math.max(...vs);
    if (hi === lo) hi = lo + 1;
    const x = (i) => L + (i / (pts.length - 1)) * pw, y = (v) => T + ph - ((v - lo) / (hi - lo)) * ph;
    for (let k = 0; k <= 3; k++) {
      const v = lo + ((hi - lo) * k) / 3;
      el("line", { x1: L, x2: L + pw, y1: y(v), y2: y(v), class: "rgrid-l" }, svg);
      el("text", { x: L - 6, y: y(v) + 4, class: "rax", "text-anchor": "end" }, svg).textContent = Math.round(v).toLocaleString();
    }
    const up = vs[vs.length - 1] >= vs[0];
    el("path", { d: pts.map((p, i) => (i ? "L" : "M") + x(i) + " " + y(p[1])).join(""), class: "rline " + (up ? "is-up" : "is-down") }, svg);
    [0, Math.floor(pts.length / 2), pts.length - 1].forEach((i) =>
      el("text", { x: x(i), y: h - 8, class: "rax", "text-anchor": i === 0 ? "start" : i === pts.length - 1 ? "end" : "middle" }, svg).textContent = pts[i][0].slice(2).replace(/-/g, "."));
    // 올리면 그날 종가
    const hit = el("rect", { x: L, y: T, width: pw, height: ph, fill: "transparent" }, svg);
    const dot = el("circle", { r: 4, class: "rdot", visibility: "hidden" }, svg);
    hit.addEventListener("mousemove", (ev) => {
      const r = svg.getBoundingClientRect();
      const i = Math.max(0, Math.min(pts.length - 1, Math.round(((ev.clientX - r.left) * (w / r.width) - L) / pw * (pts.length - 1))));
      dot.setAttribute("cx", x(i)); dot.setAttribute("cy", y(pts[i][1])); dot.setAttribute("visibility", "visible");
      const ln = [pts[i][0].replace(/-/g, "."), `종가 ${pts[i][1].toLocaleString()}원`];
      if (pts[i][2]) ln.push(`시가총액 ${money(pts[i][2])}`);
      showTip(ev, ln);
    });
    hit.addEventListener("mouseleave", () => { dot.setAttribute("visibility", "hidden"); hideTip(); });
    const info = root.querySelector("[data-pinfo]");
    if (info) {
      const c = Math.round(((vs[vs.length - 1] - vs[0]) / vs[0]) * 1000) / 10;
      info.textContent = `${vs[vs.length - 1].toLocaleString()}원 · 이 기간 ${c >= 0 ? "+" : ""}${c}%`;
    }
  }

  function rows() {
    if (st.mode === "q" && (F.quarterly || []).length) return (F.quarterly || []).slice(-Math.min(12, st.span * 4));
    return (F.annual || []).slice(-st.span);
  }

  function draw() {
    const rs = rows(), labs = rs.map((r) => r.p.replace(/^20/, "'"));
    const get = (k) => rs.map((r) => (r[k] === undefined ? null : r[k]));
    const box = (name) => root.querySelector(`[data-chart="${name}"]`);
    if (box("perf")) barLine(box("perf"), labs, [{ name: "매출", vals: get("sales"), cls: "is-blue" }],
      { line: { name: "영업이익률", vals: rs.map((r) => pct(r.op, r.sales)), unit: "%" } });
    if (box("profit")) barLine(box("profit"), labs, [
      { name: "영업이익", vals: get("op"), cls: "is-blue" }, { name: "순이익", vals: get("net"), cls: "is-gray" },
      { name: "영업현금흐름", vals: get("ocf"), cls: "is-light" }]);
    if (box("bs")) barLine(box("bs"), labs, [{ name: "자본", vals: get("equity"), cls: "is-blue" }, { name: "부채", vals: get("liab"), cls: "is-orange" }],
      { stack: true, line: { name: "부채비율", vals: rs.map((r) => pct(r.liab, r.equity)), unit: "%" } });
    if (box("mix")) {
      const tot = (F.mix || []).reduce((a, x) => a + x.value, 0);
      hbar(box("mix"), (F.mix || []).map((x, i) => ({ label: x.name, value: x.value, text: `${money(x.value)} · ${Math.round((x.value / tot) * 100)}%`, cls: i === 0 ? "is-blue" : "is-gray" })));
    }
    if (box("people")) {
      const e = F.employees || [];
      barLine(box("people"), e.map((x) => x.p), [{ name: "직원 수", vals: e.map((x) => x.head), cls: "is-blue" }],
        { fmt: (v) => (v || 0).toLocaleString(), line: { name: "1인 평균 급여(백만 원)", vals: e.map((x) => (x.pay ? Math.round(x.pay / 1e6) : null)), unit: "" } });
    }
    if (box("holders")) hbar(box("holders"), (F.holders || []).map((x, i) => ({ label: x.name, value: x.pct, text: x.pct + "%", cls: i === 0 ? "is-blue" : "is-gray" })));
    if (box("div")) {
      const dv = F.dividends || [];
      barLine(box("div"), dv.map((x) => x.p), [{ name: "주당 배당(원)", vals: dv.map((x) => x.dps), cls: "is-blue" }],
        { fmt: (v) => (v || 0).toLocaleString(), line: { name: "배당성향", vals: dv.map((x) => x.payout), unit: "%" } });
    }
    const P = F.peers || [];
    const peer = (name, f, t) => box(name) && hbar(box(name), P.map((x) => ({ label: x.name, value: f(x), text: t(f(x)), cls: x.me ? "is-blue" : "is-gray" })).filter((r) => r.value !== null));
    peer("peer-sales", (x) => (x.sales === undefined ? null : x.sales), money);
    peer("peer-margin", (x) => pct(x.op, x.sales), (v) => v + "%");
    peer("peer-roe", (x) => pct(x.net, x.equity), (v) => v + "%");
    drawPrice();
    pack();
  }

  // 두 줄 격자: 카드마다 낮은 쪽 줄에 차례로 놓고(4px 칸 단위), 끝에 짧은 쪽 마지막 카드를 늘려 두 줄 바닥을 맞춘다.
  // 넓은 카드(주가·비교)는 격자 밖이라 중간에 빈칸이 생기지 않는다. 한 줄 화면·인쇄는 CSS 대로
  function pack() {
    const g = root.querySelector(".rgrid");
    if (!g) return;
    const cards = [...g.querySelectorAll(":scope > .rcard")];
    cards.forEach((c) => { c.style.gridRow = c.style.gridColumn = c.style.minHeight = ""; });
    const cols = getComputedStyle(g).gridTemplateColumns.split(" ").length;
    if (cols < 2 || root.hasAttribute("data-print")) return;
    const bottom = [0, 0], last = [null, null];
    cards.forEach((c) => {
      const k = bottom[0] <= bottom[1] ? 0 : 1, n = Math.ceil((c.getBoundingClientRect().height + 16) / 4);
      c.style.gridColumn = String(k + 1);
      c.style.gridRow = `${bottom[k] + 1} / span ${n}`;
      bottom[k] += n; last[k] = [c, bottom[k] - n, n];
    });
    const lo = bottom[0] < bottom[1] ? 0 : 1, diff = bottom[1 - lo] - bottom[lo];
    if (diff > 0 && last[lo]) {
      const [c, start, n] = last[lo];
      c.style.gridRow = `${start + 1} / span ${n + diff}`;
      c.style.minHeight = (n + diff) * 4 - 16 + "px";
    }
  }

  function drawPrice() {
    const b = root.querySelector('[data-chart="price"]');
    if (!b) return;
    const all = F.prices || [];
    if (!all.length) return;
    const days = { "1m": 31, "3m": 92, "1y": 366, "3y": 1100 }[st.range];
    const end = new Date(all[all.length - 1][0]);
    const from = new Date(end.getTime() - days * 864e5).toISOString().slice(0, 10);
    priceLine(b, all.filter((p) => p[0] >= from));
  }

  const tabs = (sel, attr, key, after) => root.querySelectorAll(`${sel} [data-${attr}]`).forEach((b) =>
    b.addEventListener("click", () => {
      if (b.disabled) return;
      b.parentNode.querySelectorAll(".segtabs__item").forEach((x) => x.classList.toggle("is-on", x === b));
      st[key] = isNaN(+b.dataset[attr]) ? b.dataset[attr] : +b.dataset[attr];
      after();
    }));
  tabs("[data-rmode]", "mode", "mode", draw);
  tabs("[data-rspan]", "span", "span", draw);
  tabs("[data-prange]", "range", "range", drawPrice);

  // 기사 거르기: 종류 · 기간
  const nf = { kind: "all", days: 0 };
  const today = new Date();
  function filterNews() {
    const more = root.querySelector("[data-nmore]");
    const filtering = nf.kind !== "all" || nf.days;
    root.querySelectorAll(".rnews__i").forEach((li) => {
      const okK = nf.kind === "all" || li.dataset.kind === nf.kind;
      const okD = !nf.days || (today - new Date(li.dataset.date)) / 864e5 <= nf.days;
      li.hidden = !(okK && okD) || (!filtering && li.classList.contains("rnews__more") && more && more.isConnected);
    });
  }
  root.querySelectorAll("[data-nkind] [data-kind]").forEach((b) => b.addEventListener("click", () => {
    b.parentNode.querySelectorAll(".segtabs__item").forEach((x) => x.classList.toggle("is-on", x === b));
    nf.kind = b.dataset.kind; filterNews();
  }));
  root.querySelectorAll("[data-ndays] [data-days]").forEach((b) => b.addEventListener("click", () => {
    b.parentNode.querySelectorAll(".segtabs__item").forEach((x) => x.classList.toggle("is-on", x === b));
    nf.days = +b.dataset.days; filterNews();
  }));
  const more = root.querySelector("[data-nmore]");
  if (more) more.addEventListener("click", () => { more.remove(); filterNews(); });

  draw();
  window.addEventListener("load", pack);
  if (document.fonts) document.fonts.ready.then(pack);
  let t;
  window.addEventListener("resize", () => { clearTimeout(t); t = setTimeout(draw, 150); });
  if (root.hasAttribute("data-print")) {
    window.addEventListener("load", () => setTimeout(() => window.print(), 400));
  }
})();
