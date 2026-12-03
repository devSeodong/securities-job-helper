// 모든 화면 공통: 오른쪽 아래 진행 칩과, 오래 걸리는 버튼의 「처리하는 중」 표시
// 인쇄·PDF 는 어떤 화면이든 밝게 찍는다(어두운 화면 그대로 찍으면 흰 종이에 밝은 글씨가 남는다). 다 찍으면 되돌린다
(() => {
  const root = document.documentElement;
  let was = null;
  window.addEventListener("beforeprint", () => { was = root.dataset.theme || null; root.dataset.theme = "light"; });
  window.addEventListener("afterprint", () => { if (was) root.dataset.theme = was; was = null; });
  // 「PDF로 저장」: 인쇄 화면(?print=1, 늘 밝게)을 보이지 않는 창에 열어 거기서 찍는다. 보던 화면·탭은 그대로(어두우면 어두운 채)
  document.addEventListener("click", (e) => {
    const a = e.target.closest("a[data-printframe]");
    if (!a || e.ctrlKey || e.metaKey || e.shiftKey) return;
    e.preventDefault();
    document.querySelectorAll("iframe.printframe").forEach((f) => f.remove());
    const f = document.createElement("iframe");
    f.className = "printframe"; f.title = "PDF로 저장"; f.setAttribute("aria-hidden", "true");
    f.style.cssText = "position:fixed;left:-12000px;top:0;width:1100px;height:900px;border:0;";
    f.addEventListener("load", () => {
      try { f.contentWindow.addEventListener("afterprint", () => setTimeout(() => f.remove(), 500)); } catch (_) { /* 같은 앱 주소라 늘 된다 */ }
    });
    f.src = a.href;
    document.body.append(f);
  });
})();
(() => {
  // 초 → 「42초」「9분 25초」「1시간 3분」
  const fmt = s => {
    if (s == null) return "";
    s = Math.max(1, Math.round(s));
    if (s < 60) return `${s}초`;
    if (s < 3600) return `${Math.floor(s / 60)}분` + (s % 60 ? ` ${s % 60}초` : "");
    const m = Math.floor(s % 3600 / 60);
    return `${Math.floor(s / 3600)}시간` + (m ? ` ${m}분` : "");
  };

  // 1) 폴더 읽기 · 경험 장부 · 뒤에서 도는 AI 작업. 오른쪽 아래 작은 칩 하나로 보여 주고, 누르면 자세히 펼친다.
  //    도는 동안 2초, 쉴 때 10초마다 묻는다.
  const chip = document.getElementById("jobchip");
  const pill = document.getElementById("jobpill");
  const panel = document.getElementById("jobpanel");
  const esc = t => String(t ?? "").replace(/[<>&]/g, c => ({ "<": "&lt;", ">": "&gt;", "&": "&amp;" }[c]));
  let wasBusy = false;
  if (pill) pill.addEventListener("click", () => {
    panel.hidden = !panel.hidden;
    pill.setAttribute("aria-expanded", String(!panel.hidden));
    const chev = pill.querySelector(".jobchip__chev");
    if (chev) chev.textContent = panel.hidden ? "⌃" : "⌄";
  });
  async function poll() {
    let busy = false;
    try {
      const { jobs, finished = [] } = await (await fetch("/progress", { cache: "no-store" })).json();
      announce(finished);
      // 화면을 그릴 때 「하는 중」이던 표시(data-while="종류 key …")는 그 일이 목록에서 사라지면 새로 고쳐 끝난 화면으로 바꾼다
      const live = new Set(jobs.flatMap(j => [j.kind, j.key]).filter(Boolean));
      if ([...document.querySelectorAll("[data-while]")].some(x => !x.dataset.while.split(" ").some(k => live.has(k)))) {
        location.reload();
        return;
      }
      busy = jobs.length > 0;
      chip.hidden = !busy;
      if (busy) {
        const one = jobs[0];
        const pct = j => j.total ? Math.round(100 * j.done / j.total) : null;
        const count = j => j.total ? ` ${j.done}/${j.total}` : "";
        const eta = j => j.eta != null ? `약 ${fmt(j.eta >= 60 ? Math.round(j.eta / 60) * 60 : j.eta)} 남음` : "";   // 어림이라 1분 넘으면 분까지만
        pill.innerHTML = `<span class="spinner spinner--dark"></span>`
          + (jobs.length === 1
             ? `<span>${esc(one.short || one.label)}${count(one)}</span>${eta(one) ? `<small>${eta(one)}</small>` : ""}`
             : `<span>작업 ${jobs.length}개 하는 중</span>`)
          + `<i class="jobchip__chev">${panel.hidden ? "⌃" : "⌄"}</i>`;
        panel.innerHTML = jobs.map(j => `<div class="jobchip__row"><p><strong>${esc(j.label)}</strong>`
          + `<small>${[j.total ? `${j.done}/${j.total}${j.unit ? " " + j.unit : ""}` : "", eta(j), esc(j.detail)].filter(Boolean).join(" · ")}</small></p>`
          + `<div class="jobchip__track${pct(j) == null ? " is-wait" : ""}"><span style="width:${pct(j) ?? 100}%"></span></div></div>`).join("");
      } else {
        panel.hidden = true;
      }
      if (wasBusy && !busy) document.dispatchEvent(new Event("jobs:done"));
    } catch (_) { /* 앱이 꺼졌으면 조용히 */ }
    wasBusy = busy;
    setTimeout(poll, busy ? 2000 : 10000);
  }
  // 뒤에서 돌던 AI 작업이 끝나면 어느 화면에 있든 한 번 알려 준다
  const seen = (() => { try { return JSON.parse(sessionStorage.getItem("jobs:seen") || "[]"); } catch (_) { return []; } })();
  let first = true;
  function toastOf(f) {
    const el = document.createElement("div");
    el.className = "done-toast" + (f.ok ? "" : " is-error");
    el.textContent = f.text;
    el.addEventListener("click", () => el.remove());
    document.body.appendChild(el);
    setTimeout(() => el.remove(), 8000);
  }
  try {
    const kept = sessionStorage.getItem("jobs:toast");
    if (kept) { sessionStorage.removeItem("jobs:toast"); toastOf(JSON.parse(kept)); }
  } catch (_) { /* 없어도 된다 */ }
  function announce(list) {
    for (const f of list) {
      if (seen.includes(f.id)) continue;
      seen.push(f.id);
      // 그 작업의 「하는 중」이 떠 있는 화면이면 결과를 보이게 새로 고친다. 알림은 새로 고친 뒤에 보여 준다
      if ([...document.querySelectorAll("[data-job]")].some(x => x.dataset.job === f.key)) {
        try { sessionStorage.setItem("jobs:seen", JSON.stringify(seen.slice(-50)));
              sessionStorage.setItem("jobs:toast", JSON.stringify(f)); } catch (_) { /* 없어도 된다 */ }
        location.reload();
        return;
      }
      if (first) continue;   // 화면을 연 순간 이미 끝나 있던 다른 일은 넘어간다
      toastOf(f);
    }
    first = false;
    try { sessionStorage.setItem("jobs:seen", JSON.stringify(seen.slice(-50))); } catch (_) { /* 저장이 안 돼도 괜찮다 */ }
  }
  if (chip) poll();

  // 맨 위로 버튼: 한 화면 넘게 내렸을 때만 보인다
  const top = document.getElementById("totop");
  if (top) {
    const show = () => { top.hidden = window.scrollY < 400; };
    window.addEventListener("scroll", show, { passive: true });
    show();
    top.addEventListener("click", () => window.scrollTo({ top: 0, behavior: "smooth" }));
  }

  // 2) 눌렀을 때 오래 걸리는 버튼. 주소 모양으로 무엇을 하는지, 얼마나 걸리는지 알려 준다
  const HINTS = [
    [/\/panel$/, "모의 심사를 준비하고 있어요", "곧 실시간 화면으로 넘어가요"],
    [/\/essays\/\d+\/fit$/, "AI가 글자 수에 맞게 줄이고 있어요", "보통 10~30초 걸려요"],
    [/\/issues\/\d+\/(answer|refix)$/, "AI가 이 지적의 고친 문장을 만들고 있어요", "보통 10~30초 걸려요"],
    [/\/issues\/\d+\/apply$/, "고친 문장을 넣어 새 버전으로 저장하고 있어요", "잠깐이면 돼요"],
    [/\/experiences\/refresh$/, "장부를 정리하고 있어요", "AI를 여러 번 불러서 몇 분 걸릴 수 있어요"],
    [/^\/postings$/, "공고를 읽고 요건을 정리하고 있어요", "보통 20초~1분 걸려요"],
    [/\/forms\/\d+\/(fields|fill)$|\/postings\/\d+\/forms$/, "양식 칸을 찾고 채우고 있어요", "보통 10~40초 걸려요"],
    [/\/settings\/ai\/[^/]+\/install$/, "프로그램을 설치하고 있어요", "몇 분 걸릴 수 있어요. 창을 닫지 마세요"],
    [/\/materials\/(folder|rescan)$/, "폴더를 확인하고 있어요", "파일이 많으면 조금 걸려요"],
    [/\/settings\/backup$/, "백업 파일을 만들고 있어요", "자료가 많으면 조금 걸려요"],
    [/\/settings\/notion\/read\/run$/, "노션 페이지를 가져오기 시작했어요", "하위 페이지가 많으면 몇 분 걸려요"],
    [/\/settings\/notion/, "노션에 연결하고 있어요", "보통 10~30초 걸려요"],
    [/\/postings\/found\/run$/, "새 공고를 찾고 있어요", "모을 곳마다 몇 초씩 걸려요"],
    [/\/postings\/found\/\d+\/save$/, "공고를 읽고 요건을 정리하고 있어요", "보통 20초~1분 걸려요"],
    [/\/materials\/memo\/draft$/, "AI가 메모를 경험 초안으로 정리하고 있어요", "보통 10~30초 걸려요"],
    [/\/materials\/link$/, "주소의 글을 읽고 있어요", "보통 5~20초 걸려요"],
    [/\/materials\/memo$/, "메모와 첨부를 저장하고 읽고 있어요", "첨부에 사진이 있으면 글자를 읽느라 조금 걸려요"],
    [/\/materials\/tidy\/(run|undo)$/, "파일을 옮기고 빠진 게 없는지 맞춰 보고 있어요", "파일이 많으면 조금 걸려요"],
    [/\/settings\/reset\/(ledger|all)$/, "백업을 먼저 만들고 비우고 있어요", "보통 몇 초면 끝나요"],
    [/\/companies\/(\d+\/refresh|open)$/, "뉴스·공시를 읽고 회사 분석을 시작하고 있어요", "AI 정리는 뒤에서 이어져요"],
    [/\/companies\/\d+\/report$/, "기업 분석을 시작하고 있어요", "AI가 정리하는 건 뒤에서 이어져요(30초~1분)"],
    [/\/companies\/\d+\/report\/deep$/, "기업 분석 웹 서치를 시작하고 있어요", "AI가 웹을 찾아 읽는 건 뒤에서 이어져요(3~10분)"],
    [/\/companies\/\d+\/recent$/, "최근 30일 소식 찾기를 시작하고 있어요", "AI가 웹을 찾아 읽는 건 뒤에서 이어져요(2~5분)"],
    [/\/companies\/\d+\/deep$/, "심층 웹 서치를 시작하고 있어요", "AI가 웹을 찾아 읽는 건 뒤에서 이어져요(3~10분)"],
    [/\/resume\/(re)?build$/, "AI가 자료를 읽어 장부를 정리하고 있어요", "자료 양에 따라 몇 분에서 수십 분 걸려요"],
  ];
  const toast = document.getElementById("busy");
  // 지우기처럼 되돌릴 수 없는 버튼은 한 번 더 묻는다. 브라우저 기본 창 대신 앱 안 모달(sjhConfirm)
  window.sjhConfirm = (msg, ok = "확인") => new Promise(resolve => {
    let dlg = document.getElementById("sjh-confirm");
    if (!dlg) {
      dlg = document.createElement("dialog");
      dlg.id = "sjh-confirm";
      dlg.className = "modal modal--confirm";
      dlg.innerHTML = '<p class="modal__msg"></p><div class="modal__btns">' +
        '<button type="button" class="btn btn--weak" value="no">취소</button>' +
        '<button type="button" class="btn btn--primary" value="yes"></button></div>';
      document.body.appendChild(dlg);
    }
    dlg.querySelector(".modal__msg").textContent = msg;
    dlg.querySelector('[value="yes"]').textContent = ok;
    const done = v => { dlg.onclose = null; if (dlg.open) dlg.close(); resolve(v); };
    dlg.querySelectorAll("button").forEach(b => { b.onclick = () => done(b.value === "yes"); });
    dlg.onclose = () => done(false);   // Esc
    dlg.showModal();
    dlg.querySelector('[value="no"]').focus();
  });
  document.addEventListener("submit", e => {
    const form = e.target;
    const msg = form.dataset && form.dataset.confirm;
    if (!msg) return;
    if (form.dataset.confirmed) { delete form.dataset.confirmed; return; }
    e.preventDefault();
    e.stopImmediatePropagation();
    const submitter = e.submitter;
    sjhConfirm(msg, form.dataset.confirmOk || "확인").then(yes => {
      if (!yes) return;
      form.dataset.confirmed = "1";
      form.requestSubmit(submitter || undefined);
    });
  }, true);
  document.addEventListener("submit", e => {
    const form = e.target;
    if (e.defaultPrevented || form.method.toLowerCase() !== "post" || form.dataset.nobusy != null) return;
    const path = new URL(form.action, location.href).pathname;
    const hint = HINTS.find(([re]) => re.test(path));
    const btn = e.submitter || form.querySelector("[type=submit], button:not([type])");
    // 같은 버튼을 두 번 눌러 AI 를 두 번 부르지 않게. 값이 있는 버튼은 보낸 뒤에 막는다
    if (btn) setTimeout(() => { btn.disabled = true; btn.classList.add("is-busy"); }, 0);
    if (!hint) return;
    const start = Date.now();
    const draw = () => {
      toast.innerHTML = `<span class="spinner"></span><p><strong>${hint[1]}</strong>`
        + `<small>${fmt((Date.now() - start) / 1000) || "0초"} 지났어요 · ${hint[2]}</small></p>`;
    };
    draw();
    toast.hidden = false;
    setInterval(draw, 1000);
  });
  // 뒤로 가기로 돌아왔을 때 막힌 버튼·표시를 되돌린다
  window.addEventListener("pageshow", ev => {
    if (!ev.persisted) return;
    document.querySelectorAll("button.is-busy").forEach(b => { b.disabled = false; b.classList.remove("is-busy"); });
    if (toast) toast.hidden = true;
  });

  // 확인된 정보 「고치기」: 줄 아래에 입력 칸을 펼친다
  document.addEventListener("click", e => {
    const open = e.target.closest("[data-edit]");
    const cancel = e.target.closest("[data-edit-cancel]");
    const row = (open || cancel)?.closest(".kv__row");
    if (!row) return;
    const box = row.querySelector(".kvedit");
    box.hidden = !!cancel;
    row.querySelector("[data-edit]").hidden = !cancel;
    if (open) box.querySelector("input")?.focus();
  });

  // 파일을 고르면 바로 올린다(「올리기」를 또 누르지 않게)
  document.addEventListener("change", e => {
    const input = e.target.closest("input[type=file][data-autosubmit]");
    if (input && input.files.length) input.form.requestSubmit();
  });

  // 보던 자리 지키기. 같은 화면이 다시 뜨는 모든 경우(폼 저장 뒤 돌아옴, AI 작업이 끝나 새로 고침, 「화면 새로 고침」,
  // 뒤로 가기)에 보던 자리에 머문다. 주소 끝 #자리(#review·#fb·#others …)보다 보던 자리가 먼저다.
  // 다른 화면의 링크로 처음 들어올 때만 #자리나 맨 위로 간다.
  // 버튼마다 따로 막지 않고 떠날 때(pagehide) 늘 적어 두고, 뜰 때 「같은 화면이 다시 뜬 것」인지만 본다.
  try {
    if ("scrollRestoration" in history) history.scrollRestoration = "manual";   // 브라우저가 따로 옮기지 않게
    const key = "scroll:" + location.pathname;
    const keep = () => { try { sessionStorage.setItem(key, String(window.scrollY)); } catch (_) { /* 없어도 된다 */ } };
    window.addEventListener("pagehide", keep);
    document.addEventListener("submit", e => { if (!e.defaultPrevented) keep(); });
    const y = sessionStorage.getItem(key);
    sessionStorage.removeItem(key);
    const nav = (performance.getEntriesByType && performance.getEntriesByType("navigation")[0] || {}).type;
    let from = "";
    try { from = document.referrer ? new URL(document.referrer).pathname : ""; } catch (_) { /* 없어도 된다 */ }
    const again = nav === "reload" || nav === "back_forward" || from === location.pathname;
    if (y !== null && again) {
      const stay = () => window.scrollTo(0, Number(y));
      stay();
      // 브라우저는 다 뜰 때까지 #자리로 몇 번 더 옮기고, 글꼴·그림이 늦게 들어오면 높이가 바뀌어서 다 뜬 뒤에도 한 번 더 둔다
      document.addEventListener("DOMContentLoaded", stay, {once: true});
      window.addEventListener("load", () => { stay(); requestAnimationFrame(stay); }, {once: true});
    }
  } catch (_) { /* 없어도 된다 */ }

  // 목록 찾기: <input type="search" data-find="#목록" data-find-item="줄 선택자" data-find-group="묶음|더 큰 묶음">
  // 낱말을 띄어 쓰면 모두 들어간 줄만 남긴다. 줄의 data-q 가 있으면 그 글, 없으면 화면 글로 찾는다.
  document.querySelectorAll("input[data-find]").forEach(inp => {
    const box = document.querySelector(inp.dataset.find);
    if (!box) return;
    const sel = inp.dataset.findItem;
    const groups = (inp.dataset.findGroup || "").split("|").filter(Boolean);
    const live = sel.split(",").map(x => x.trim() + ":not(.is-nofind)").join(", ");
    const none = document.createElement("p");
    none.className = "muted small find-none";
    none.hidden = true;
    if (/^(UL|OL|TABLE|TBODY)$/.test(box.tagName)) box.after(none); else box.append(none);
    const run = () => {
      const words = inp.value.trim().toLowerCase().split(/\s+/).filter(Boolean);
      let n = 0;
      box.querySelectorAll(sel).forEach(it => {
        const text = (it.dataset.q || it.textContent).toLowerCase();
        const ok = words.every(w => text.includes(w));
        it.classList.toggle("is-nofind", !ok);
        if (ok && !it.hidden) n += 1;
      });
      groups.forEach(g => box.querySelectorAll(g).forEach(el => {
        el.classList.toggle("is-nofind", words.length > 0 && !el.querySelector(live));
      }));
      box.classList.toggle("is-finding", words.length > 0);
      none.hidden = !(words.length && n === 0);
      none.textContent = `「${inp.value.trim()}」와 맞는 게 없어요.`;
      const out = inp.dataset.findCount && document.querySelector(inp.dataset.findCount);
      if (out) out.textContent = words.length ? `${n}개 찾았어요` : "";
    };
    inp.addEventListener("input", run);
    inp.addEventListener("keydown", e => { if (e.key === "Escape") { inp.value = ""; run(); } });
    document.addEventListener("sjh:refilter", run);
    if (inp.value) run();
  });

  // 「⭐ 즐겨찾기만」 같은 단추: 찾기 칸에 그 낱말을 넣었다 뺐다 한다
  document.querySelectorAll("[data-find-fill]").forEach(b => b.addEventListener("click", () => {
    const inp = document.querySelector("input[data-find]");
    if (!inp) return;
    const on = inp.value.trim() !== b.dataset.findFill;
    inp.value = on ? b.dataset.findFill : "";
    b.classList.toggle("is-on", on);
    inp.dispatchEvent(new Event("input"));
  }));

  // 「저장했어요」 같은 알림은 화면 위에 박지 않고 아래에 잠깐 떴다 사라진다
  document.querySelectorAll("p.toast[data-flash]").forEach(t => {
    t.classList.add("toast--float");
    t.addEventListener("click", () => t.remove());
    setTimeout(() => t.classList.add("is-leaving"), t.classList.contains("toast--error") ? 7000 : 4000);
    setTimeout(() => t.remove(), t.classList.contains("toast--error") ? 7400 : 4400);
  });
})();

// MD 에디터([data-mdedit], 템플릿 _mdedit.html): 쓰기·미리 보기, 기호 넣기, 목록 이어 쓰기
(() => {
  document.querySelectorAll("[data-mdedit]").forEach(box => {
    const ta = box.querySelector(".mdedit__text"), view = box.querySelector(".mdedit__view");
    const tools = box.querySelector("[data-mdtools]");
    const wrap = (a, b) => {
      const [s, e] = [ta.selectionStart, ta.selectionEnd];
      ta.setRangeText(a + (ta.value.slice(s, e) || "굵게") + b, s, e, "select");
    };
    const prefix = (p) => {
      const s = ta.value.lastIndexOf("\n", ta.selectionStart - 1) + 1;
      let n = 0;
      const lines = ta.value.slice(s, ta.selectionEnd).split("\n")
        .map(l => (typeof p === "function" ? p(++n) : p) + l.replace(/^(#{1,4}\s+|[-*]\s+|\d+[.)]\s+)/, ""));
      ta.setRangeText(lines.join("\n"), s, ta.selectionEnd, "end");
    };
    const act = {
      h: () => prefix("## "), b: () => wrap("**", "**"), ul: () => prefix("- "), ol: () => prefix(n => n + ". "),
      frame: () => {
        const at = ta.selectionStart, pre = at && ta.value[at - 1] !== "\n" ? "\n\n" : "";
        ta.setRangeText(pre + (box.dataset.frame || ""), at, ta.selectionEnd, "end");
      },
    };
    tools.addEventListener("click", e => { const b = e.target.closest("[data-md]"); if (!b) return; ta.focus(); act[b.dataset.md](); });
    ta.addEventListener("keydown", e => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "b") { e.preventDefault(); act.b(); }
      if (e.key === "Enter" && !e.shiftKey && !e.isComposing) {   // 목록 줄에서 Enter: 다음 줄에도 같은 기호
        const s = ta.value.lastIndexOf("\n", ta.selectionStart - 1) + 1;
        const m = ta.value.slice(s, ta.selectionStart).match(/^(\s*)([-*]|(\d+)[.)])\s+(.*)$/);
        if (!m) return;
        e.preventDefault();
        if (!m[4]) { ta.setRangeText("", s, ta.selectionStart, "end"); return; }   // 빈 목록 줄이면 목록을 끝낸다
        ta.setRangeText("\n" + m[1] + (m[3] ? (Number(m[3]) + 1) + "." : m[2]) + " ", ta.selectionStart, ta.selectionEnd, "end");
      }
    });
    const show = async (on) => {
      box.querySelectorAll("[data-mdtab]").forEach(x => x.classList.toggle("is-on", (x.dataset.mdtab === "view") === on));
      ta.hidden = on; view.hidden = !on; tools.hidden = on;
      if (!on) return;
      const fd = new FormData(); fd.append("body", ta.value);
      try { view.innerHTML = await (await fetch("/md/preview", {method: "POST", body: fd})).text(); }
      catch (_) { view.textContent = "미리 보기를 그리지 못했어요."; }
    };
    box.querySelectorAll("[data-mdtab]").forEach(t => t.addEventListener("click", () => show(t.dataset.mdtab === "view")));
    if (box.dataset.start === "view") show(true);
  });
})();

// 왼쪽 아래 「화면 새로 고침」: 앱 창에서 F5 를 모를 때도 새 공고·새 자료를 다시 불러온다
document.addEventListener("click", (e) => {
  const b = e.target.closest("[data-reload]");
  if (b) location.reload();
});
// ⭐ 즐겨찾기(form.starf): 화면을 다시 읽지 않고 그 자리에서 켜고 끈다(스크롤도 그대로)
document.addEventListener("submit", async (e) => {
  const f = e.target.closest("form.starf");
  if (!f) return;
  e.preventDefault();
  const b = f.querySelector(".starb");
  try {
    const r = await fetch(f.action, { method: "POST", body: new FormData(f), headers: { "X-SJH-Fetch": "1" } });
    if (!r.ok) throw new Error(r.status);
    const on = !!(await r.json()).star;
    b.classList.toggle("is-on", on);
    b.textContent = on ? "★" : "☆";
    b.setAttribute("aria-pressed", String(on));
    b.title = on ? "즐겨찾기 풀기" : (b.dataset.offTitle || "즐겨찾기");
    const row = f.closest("[data-q], tr, details");
    if (row) {
      row.toggleAttribute("data-star", on);
      if (row.dataset.q !== undefined) row.dataset.q = (on ? "즐겨찾기 ⭐ " : "") + row.dataset.q.replace(/^즐겨찾기 ⭐ /, "");
    }
    const n = document.querySelectorAll("[data-star]").length;
    document.querySelectorAll("[data-star-count]").forEach((c) => { c.textContent = n; c.closest("button").hidden = !n; });
  } catch (_) { f.submit(); }   // 안 되면 예전처럼 보내서 다시 읽는다
});
// 표 줄(tr data-href) 어디를 눌러도 그 상세로. 줄 안의 링크·버튼·칸·글 고르기는 그대로
document.addEventListener("click", (e) => {
  const r = e.target.closest("tr[data-href]");
  if (!r || e.defaultPrevented || e.target.closest("a, button, form, input, select, textarea, label, summary, details")) return;
  if (String(window.getSelection && window.getSelection()) !== "") return;
  if (e.ctrlKey || e.metaKey) window.open(r.dataset.href, "_blank"); else location.href = r.dataset.href;
});
