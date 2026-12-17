// 커리어원장 · 화면에 붙는 스크립트(모든 프레임). 사이트마다 맞추지 않고 화면 구조(HTML)에서 칸을 읽는다.
// 지키는 것: 비밀번호 칸은 자리만 세고 값은 읽지 않는다. 비밀번호·체크(동의)·파일 칸은 앱이 절대 넣지 않는다.
// 제출·다음·임시 저장 버튼은 누르지 않는다. 누르는 단추는 줄을 늘리는 「+·추가」와, 화면 지도가 줄 적기 덩어리 안에서 짚은
// 「입력사항 저장·등록」 꼴 단추뿐(S.pressRow, 글 모양을 한 번 더 본다).
(() => {
if (window.__sjh) return;
const S = (window.__sjh = {});
const BLUE = "#3182f6", ORANGE = "#ff8a00";
const fieldShapes = new WeakMap();

// 브라우저 검증 중 사이트가 정한 규칙만 본다. step 을 안 적은 number 칸은 브라우저 기본 step=1 이라
// 학점 3.5 도 stepMismatch 로 잡히는데, 사이트는 그 값을 받으므로 오류로 보지 않는다.
const badValue = (el) => {
  const v = el.validity;
  if (!v || v.valid) return false;
  if (v.stepMismatch && !el.hasAttribute("step")) {
    return v.badInput || v.patternMismatch || v.rangeOverflow || v.rangeUnderflow || v.tooLong || v.tooShort
      || v.typeMismatch || v.valueMissing || v.customError;
  }
  return true;
};

// 사이트의 표준 검증 신호만 읽는다. 오류 문구·숨은 선택 코드는 전송하지 않는다.
const fieldIssue = (el) => {
  if (!el || el.disabled || ["password", "file", "hidden", "checkbox", "radio"].includes(el.type)) return "";
  if (el.getAttribute("aria-invalid") === "true" || (el.value && badValue(el))) return "invalid";
  const error = el.getAttribute("aria-errormessage");
  if (error && error.split(/\s+/).some((id) => { const e = document.getElementById(id); return e && e.getClientRects().length && e.textContent.trim(); })) return "invalid";
  // 이름/코드 쌍이 한 묶음 안에 유일할 때만 선택 여부를 판단한다. 코드 자체는 읽어 보내지 않는다.
  if (el.value && el.hasAttribute("data-sjh-search")) {
    const name = (el.name || el.id || "").toLowerCase();
    const stem = name.replace(/(?:name|nm|label|text)$/, "");
    if (stem && stem !== name) {
      let box = el.parentElement;
      for (let i = 0; box && i < 3; i++, box = box.parentElement) {
        const codes = [...box.querySelectorAll('input[type="hidden"]')].filter((x) =>
          [stem + "code", stem + "cd", stem + "id"].includes((x.name || x.id || "").toLowerCase()));
        if (codes.length) return codes.length === 1 && !codes[0].value.trim() ? "unselected" : "";
      }
    }
  }
  return "";
};

// 검색 버튼: 칸 가까이(같은 부모~2단계 위)에 「검색·찾기·조회」 글이 있는 버튼
const SEARCH_RE = /검색|찾기|조회|우편\s*번호|search|find|zip|post\s*code/i;   // 우편번호 버튼으로 고르는 주소 칸도
const btnText = (b) => ((b.innerText || b.value || b.title || b.getAttribute("aria-label") || "") + "").replace(/\s+/g, " ").trim();
const searchBtn = (el) => {
  let node = el.parentElement;
  for (let i = 0; i < 3 && node; i++, node = node.parentElement) {
    const bs = [...node.querySelectorAll("button, a, input[type=button], [role=button]")].filter((b) => SEARCH_RE.test(btnText(b)));
    if (bs.length === 1) return bs[0];
    if (bs.length > 1) return bs.sort((a, b) => dist(el, a) - dist(el, b))[0];
  }
  return null;
};
const inlineSearch = (el) => el.tagName === "INPUT" && !el.readOnly
  && ((el.type || "").toLowerCase() === "search" || /검색|search/i.test(el.getAttribute("placeholder") || ""));
const dist = (a, b) => { const r = a.getBoundingClientRect(), q = b.getBoundingClientRect(); return Math.abs(r.top - q.top) * 3 + Math.abs(r.right - q.left); };

// 열린 shadow DOM 안쪽 칸까지(웹 컴포넌트로 만든 지원서). 닫힌 shadow 는 볼 수 없다
const deep = (sel, root = document) => {
  const out = [...root.querySelectorAll(sel)];
  const walk = (r) => { for (const e of r.querySelectorAll("*")) if (e.shadowRoot) { out.push(...e.shadowRoot.querySelectorAll(sel)); walk(e.shadowRoot); } };
  walk(root);
  return out;
};
// 사이트가 만든 펼침 목록(<select> 가 아닌 div 단추를 누르면 몸통 끝에 보기 목록이 그려지는 antd Dropdown·Select, role=combobox …).
// 숨은 <select> 도 값 칸도 없어서 단추에 보이는 글이 곧 값이다. 비었을 때는 「성별을 선택해 주세요.」「병역구분」 같은 안내 글을 보여 준다
const TRIG = "[class*=ant-dropdown-trigger],.ant-select-selector,[aria-haspopup=listbox],[aria-haspopup=menu],[role=combobox]:not(input):not(select):not(textarea)";
// 화면 틀(머리글·메뉴·바닥글). 그 안의 칸은 사이트 검색창·주소 표시 같은 것이라 지원서 칸이 아니다
const FRAME = "header,nav,footer,[role=navigation],[role=banner],[role=menubar],[role=contentinfo]";
const MENU = "[role=listbox],[role=menu],.ant-dropdown,.ant-select-dropdown,[class*=dropdown-menu],[class*=DropdownMenu]";
const COMBO_PH = /(선택|입력)\s*(해\s*주\s*(세요|십시오)|하세요|하십시오)?[.\s]*$|^[-\s]*$|(구분|여부|형태|종류|유형|분류)$/;
const isCombo = (el) => !!el && el.nodeType === 1 && el.hasAttribute("data-sjh-combo");
const comboText = (el) => {
  const x = el.querySelector(".ant-select-selection-item,.ant-select-selection-placeholder");
  // 화살표 글자(▾ ▼ ⌄)처럼 앞뒤에 붙은 기호는 값이 아니다
  return ((x || el).innerText || "").replace(/\s+/g, " ").replace(/^[^\p{L}\p{N}(]+|[^\p{L}\p{N})]+$/gu, "").trim();
};
const comboEmpty = (el) => {
  if (el.querySelector(".ant-select-selection-placeholder")) return true;
  const t = comboText(el);
  return !t || t === el.getAttribute("data-sjh-ph") || COMBO_PH.test(t);
};

S.scan = (base, within) => {
  const prefix = base + Math.random().toString(36).slice(2, 6) + "_";
  // within: 지도에서 받은 줄 적기 묶음(그 묶음 안 단추·칸 하나의 data-sjh)만 다시 읽는다. 다른 칸의 표시(data-sjh)는 그대로 둔다
  const inside = within ? boxOfMark(within) : null;
  if (within && !inside) return [];
  // 앞서 읽을 때 붙인 표시를 먼저 다 뗀다(다시 읽는 범위 안만). 안 떼면 이번에 칸이 아니게 된 요소(사이트가 같은 div 를 다른
  // 모양으로 다시 그림)에 옛 표시가 남아, 그 안의 진짜 칸들이 「표시 안의 표시」로 화면 개요에서 빠졌다(우리FIS 마지막 화면)
  for (const e of deep("[data-sjh]")) if (!inside || inside.contains(e)) e.removeAttribute("data-sjh");
  if (!inside || !S.marks) S.marks = new Set();

  const txt = (s) => (s || "").replace(/\s+/g, " ").trim();
  // 「답변을 선택하세요.」「- 선택 -」 같은 안내 글은 이름표가 아니다(목록 단추·첫 보기 글)
  const PH = /^[-\s]*(답변|항목|내용|값)?[을를]?\s*(선택|입력)\s*(하세요|해\s*주세요|하십시오)?[.\s-]*$/;
  const NOTE = /(^|[\s_-])(guide|help|hint|notice|desc\w*|tip|caution|wrapGuide)($|[\s_-])/i;
  // 기간 두 칸 사이 구분 글자(「~」「-」)도 이름표가 아니다
  const SEP = /^[-=_.~～〜–—\s]*$/;
  const lab = (s) => { const t = txt(s); return PH.test(t) || SEP.test(t) ? "" : t; };
  const CTRL = "input:not([type=hidden]):not([type=button]):not([type=submit]),select,textarea";
  // 「입학/졸업 연도 [년][월] ~ [년][월]」: 「~」 앞이면 시작, 뒤면 끝(같은 이름표를 받는 칸을 가른다).
  // 「-」는 전화번호(010 - 1234 - 5678)에도 쓰여서 기간 구분으로 보지 않는다
  const half = (el) => {
    let node = el;
    for (let i = 0; i < 4 && node.parentElement; i++) {
      node = node.parentElement;
      const ctrls = [...node.querySelectorAll(CTRL)];
      if (ctrls.length < 2) continue;      // 이 칸 하나만 든 덩어리면 더 위로
      if (ctrls.length > 8) return "";
      const w = document.createTreeWalker(node, NodeFilter.SHOW_TEXT);
      for (let t = w.nextNode(); t; t = w.nextNode()) {
        const v = txt(t.nodeValue);
        if (!/^[~～〜]$/.test(v) || t.parentElement.closest("select,option,button,label")) continue;
        const before = ctrls.filter((c) => c.compareDocumentPosition(t) & Node.DOCUMENT_POSITION_FOLLOWING);
        const after = ctrls.filter((c) => c.compareDocumentPosition(t) & Node.DOCUMENT_POSITION_PRECEDING);
        if (!before.length || !after.length) continue;
        return before.includes(el) ? "start" : "end";
      }
      return "";   // 다른 칸이 처음 같이 든 덩어리(한 줄)에서만 본다: 옆 줄의 「~」를 빌려 오지 않게
    }
    return "";
  };
  // 이름표에 반쪽을 붙인다: 「입학/졸업 연도」 → 「입학 연도」·「졸업 연도」, 그 밖엔 「재학기간 시작」·「재학기간 종료」
  const halved = (label, h) => {
    if (!h || !label) return label;
    const m = /^(.*?)([^\s/]+)\s*\/\s*([^\s/]+)(.*)$/.exec(label);
    if (m) return txt(m[1] + (h === "start" ? m[2] : m[3]) + m[4]);
    return /(시작|종료|끝)$/.test(label) ? label : `${label} ${h === "start" ? "시작" : "종료"}`;
  };
  // 긴 글 칸 옆 글자 수 표시(「0/800」「0 / 1,000자」「(0자/800자)」). maxlength 없이 스크립트로만 세는 지원서가 많다.
  // 칸 바로 위 덩어리 셋까지에서, 다른 칸이 없는 덩어리 안의 짧은 글만 본다. 바이트로 세는 표시는 글자 수가 아니라서 버린다
  const CNT = /^\(?\s*[\d,]+\s*(?:자|글자)?\s*\/\s*(?:최대\s*)?([\d,]+)\s*(자|글자|byte|bytes|바이트)?\s*\)?$/i;
  const counter = (el) => {
    let box = el.parentElement;
    for (let up = 0; box && up < 3; up++, box = box.parentElement) {
      if (box.querySelectorAll("textarea, input:not([type=hidden])").length > 1) break;
      for (const t of box.querySelectorAll("span, em, p, div, small, strong, b, i, label")) {
        if (t.children.length > 2) continue;
        const m = CNT.exec(txt(t.textContent));
        if (m && !/byte|바이트/i.test(m[2] || "")) {
          const n = parseInt(m[1].replace(/,/g, ""), 10);
          if (n >= 50 && n <= 20000) return n;
        }
      }
    }
    return null;
  };
  const shown = (el) => {
    const r = el.getBoundingClientRect(), s = getComputedStyle(el);
    if (!((r.width > 0 || r.height > 0) && s.visibility !== "hidden" && s.display !== "none")) return false;
    // 주소 복사용처럼 화면 밖(left:-9999px)·투명하게 숨겨 둔 칸은 동생이 적는 칸이 아니다
    if (r.right + scrollX <= 0 || r.bottom + scrollY <= 0 || Number(s.opacity) === 0) return false;
    if (el.tagName === "TEXTAREA" && (r.width < 20 || r.height < 10)) return false;
    return true;
  };
  // 칸 주변 글에서 이름표 찾기: 표의 왼쪽 칸 → 표 머리글 → 앞 형제 → 부모 글 → placeholder
  const around = (el) => {
    // 목록 칸의 첫 보기가 안내(「장애정도」「계급을 선택하세요.」)면 그게 이름
    if (el.tagName === "SELECT" && el.options.length && !el.options[0].value && lab(el.options[0].text)) {
      const o = lab(txt(el.options[0].text).replace(/\s*[을를]?\s*(선택|입력)\s*(하세요|해\s*주세요|하십시오)?[.\s]*$/, ""));
      // 「년」「월」「일」 같은 날짜 조각 안내는 칸 이름이 아니다(이름은 앞 칸의 「생년월일」)
      if (o && !/^(년|연|월|일|연도|년도|yyyy|mm|dd)$/i.test(o)) return o;
    }
    const cell = el.closest("td,th");
    const g = grid(el);
    if (g) return g.col;
    if (cell) {
      let p = cell.previousElementSibling;
      while (p) { const t = lab(bare(p)); if (t) return t; p = p.previousElementSibling; }
      const row = cell.parentElement, table = cell.closest("table");
      if (table && row) {
        const idx = [...row.children].indexOf(cell);
        const head = table.querySelector("thead tr") || table.rows[0];
        if (head && head !== row && head.children[idx]) { const t = txt(head.children[idx].innerText); if (t) return t; }
      }
    }
    const fs = el.closest("fieldset");
    let node = el;
    for (let i = 0; i < 4 && node; i++) {
      let p = node.previousElementSibling;
      while (p) {
        // 다른 칸이 든 덩어리(라디오 묶음 …)의 글은 그 칸의 보기라서 이름표로 쓰지 않는다
        // 안내 글 덩어리(「※ …」, class guide·help·notice …)도 이름표가 아니다
        if (!p.matches("input,select,textarea,button") && !p.querySelector("input:not([type=hidden]),select,textarea,button")
            && !NOTE.test(typeof p.className === "string" ? p.className : "")) {
          const t = lab(p.innerText);
          if (/^[※*·•]/.test(t) && t.length > 20) { p = p.previousElementSibling; continue; }
          if (t && t.length <= 300) return t;
        }
        p = p.previousElementSibling;
      }
      node = node.parentElement;
      if (node === fs) break;
    }
    if (fs) { const lg = fs.querySelector("legend"); if (lg && txt(lg.innerText)) return txt(lg.innerText); }
    const ph = lab(el.getAttribute("placeholder") || el.getAttribute("title") || "");
    if (ph) return ph;

    // 이름표가 따로 없고 묶음 제목이 곧 질문인 화면(「장애여부」 제목 아래 비대상·대상)
    return (section(el).split(" > ").pop() || "");
  };
  // 격자 표(머리글 줄 「학교명 | 전공 | 입학년월」 + 줄마다 맨 앞 「고등학교」「대학교」): 칸 이름은 그 열 머리글, 줄 이름은 묶음에 붙인다
  const grid = (el) => {
    const cell = el.closest("td"), row = cell && cell.parentElement, table = cell && cell.closest("table");
    if (!table || !row) return null;
    const head = table.querySelector("thead tr") || table.rows[0];
    if (!head || head === row || head.closest("table") !== table || [...head.children].some((c) => c.tagName !== "TH")) return null;
    const first = row.children[0];
    if (!first || first.tagName !== "TH" || first === cell) return null;
    const idx = [...row.children].indexOf(cell), h = head.children[idx];
    const col = h ? lab(txt(h.innerText)) : "", name = lab(txt(first.innerText));
    return col && name ? { col, row: name } : null;
  };
  // 보이는 글(innerText)에서 안에 든 목록·글 칸의 글만 뺀다(숨은 글은 원래 안 들어온다)
  const bare = (l) => {
    let t = l.innerText || "";
    for (const x of l.querySelectorAll("select,textarea")) { const v = x.innerText || ""; if (v) t = t.replace(v, " "); }
    return t;
  };
  const own = (el) => {
    // 칸을 감싼 <label> 은 그 안의 목록 보기 글(「계급을 선택하세요 이병 일병 …」)까지 innerText 에 들어온다 → 칸 글은 빼고 읽는다
    if (el.labels && el.labels.length) { const t = lab([...el.labels].map(bare).join(" ")); if (t) return t; }
    if (el.getAttribute("aria-label")) return txt(el.getAttribute("aria-label"));
    // 칸에 단 설명(title="상세 주소")은 둘레의 큰 이름표(「현주소」)보다 그 칸을 정확히 말한다
    if (el.tagName !== "SELECT" && lab(el.getAttribute("title"))) return lab(el.getAttribute("title"));
    const by = el.getAttribute("aria-labelledby");
    if (by) { const t = txt(by.split(/\s+/).map((i) => ((el.getRootNode().getElementById ? el.getRootNode() : document).getElementById(i) || {}).innerText || "").join(" ")); if (t) return t; }
    return "";
  };
  // 칸이 속한 묶음 이름. 「고등학교 > 재학기간」처럼 큰 제목까지 이어 붙인다(고등학교·대학교 칸을 가르려고)
  const H = "h1,h2,h3,h4,h5,h6,legend,caption";
  const level = (h) => (/^H(\d)$/.exec(h.tagName) || [0, 7])[1] * 1;
  // 필수 칸 표시: 칸 가까운 이름표가 「*」「★」로 시작·끝나거나 required·essential 같은 표시 요소를 품음
  const STAR = "[class*=required],[class*=essential],[class*=necessary],[class*=must],[class*=Required],[class*=Essential]";
  const starred = (el) => {
    let p = el.parentElement;
    for (let i = 0; i < 3 && p; i++, p = p.parentElement) {
      // 이 칸 앞에 오는 이름표 중 가장 가까운 것(같은 덩어리의 다른 칸 이름표를 보지 않게)
      const ls = [...p.querySelectorAll("label, th, dt, .title, .label")]
        .filter((x) => x.contains(el) || (x.compareDocumentPosition(el) & Node.DOCUMENT_POSITION_FOLLOWING));
      const l = ls[ls.length - 1];
      if (l && !l.contains(el) && (/^\s*[*★]|[*★]\s*$/.test(l.innerText || "") || l.querySelector(STAR) || l.matches(STAR))) return true;
      if (l && l.contains(el) && /^\s*[*★]/.test(l.innerText || "")) return true;
    }
    return false;
  };
  // 제목 옆에 붙은 안내(<span class="guide">24.12.06 이후 점수만 인정</span>)는 묶음 이름이 아니다
  const head = (h) => {
    if (![...h.querySelectorAll("*")].some((e) => NOTE.test(e.className || ""))) return txt(h.innerText);
    const c = h.cloneNode(true);
    for (const e of [...c.querySelectorAll("*")]) if (NOTE.test(e.className || "")) e.remove();
    return txt(c.textContent);
  };
  const section = (el) => {
    const found = [];
    let want = 9, node = el;
    for (let i = 0; i < 14 && node && found.length < 3; i++) {
      let p = node.previousElementSibling;
      while (p && found.length < 3) {
        const hs = p.matches(H) ? [p] : (p.querySelectorAll ? [...p.querySelectorAll(H)] : []);
        const h = hs[hs.length - 1];   // 그 덩어리 안 마지막 제목이 가장 가깝다
        if (h && head(h) && level(h) < want) { found.unshift(head(h).slice(0, 30)); want = level(h); }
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
  // 칸 덩어리 맨 앞 이름표가 <label> 이 아니라 글 칸 모양(contenteditable div.label, 「EditableLabel」)인 채용 솔루션 화면.
  // 그 덩어리에 칸이 하나(또는 라디오 한 묶음)면 그게 칸 이름이고, 여럿이면(경력사항: 회사명·입사일·직급 …) 묶음 이름이라 칸 이름은 칸 안 안내 글로 읽는다
  const LBL = ".label,[class*=Label__Input],[class*=FieldLabel],[class*=field-label],[class*=FormLabel]";
  const blocks = new WeakMap();
  let nb = 0;
  const block = (el) => {
    let node = el.parentElement;
    for (let i = 0; i < 10 && node && node !== document.body; i++, node = node.parentElement) {
      const ls = [...node.querySelectorAll(LBL)].filter((x) => !x.querySelector(CTRL) && x.tagName !== "LABEL"
        && lab(x.innerText) && lab(x.innerText).length <= 60 && (x.compareDocumentPosition(el) & Node.DOCUMENT_POSITION_FOLLOWING));
      if (!ls.length) continue;
      const cs = [...node.querySelectorAll(CTRL)].filter((c) => !["checkbox", "hidden"].includes((c.type || "").toLowerCase()));
      const ts = [...node.querySelectorAll(TRIG)].filter((t) => !(t.parentElement && t.parentElement.closest(TRIG)));
      const count = cs.filter((c) => (c.type || "").toLowerCase() !== "radio").length + (cs.some((c) => (c.type || "").toLowerCase() === "radio") ? 1 : 0) + ts.length;
      if (!blocks.has(node)) blocks.set(node, "b" + (nb++));
      return { text: lab(ls[ls.length - 1].innerText), many: count > 1, id: blocks.get(node) };
    }
    return null;
  };
  // 달력 칸(antd DatePicker 처럼 누르면 달력이 뜨는 읽기 전용 칸): 글자로는 못 넣어서 「차례대로 하기」가 달력을 열어 고른다(S.calendar)
  const picker = (el) => el.readOnly && !!el.closest("[class*=picker],[class*=Picker]");
  const out = [], radios = {};
  // 접힌 드롭다운·닫힌 목록 안의 선택지(조상이 display:none): 칸이 아니라 그 목록 단추로 고르는 것이라 읽지 않는다
  const closed = (el) => { for (let p = el.parentElement; p && p !== document.body; p = p.parentElement) if (getComputedStyle(p).display === "none") return true; return false; };
  // 같은 name 체크 칸이 3개 넘게 모이면(설문형 「두 가지 고르기」) 한 칸으로 묶는다. 동의 체크는 대개 하나씩이라 그대로
  const boxes = {};
  for (const c of deep("input[type=checkbox]")) if (c.name) boxes[c.name] = (boxes[c.name] || 0) + 1;
  let n = 0;
  for (const el of deep("input, textarea, select, " + TRIG)) {
    if (inside && !inside.contains(el)) continue;
    if (el.closest(FRAME)) continue;
    if (!/^(INPUT|SELECT|TEXTAREA)$/.test(el.tagName)) {
      // 사이트가 만든 펼침 목록 단추. 머리글·메뉴의 펼침 단추, 다른 단추 안 단추, 글을 치는 검색형 목록(칸이 따로 읽힘)은 뺀다
      if (el.parentElement && el.parentElement.closest(TRIG)) continue;
      if (el.closest(MENU)) continue;
      if ([...el.querySelectorAll("input,textarea,select")].some((c) => !c.readOnly && (c.type || "").toLowerCase() !== "hidden")) continue;
      if (!shown(el)) continue;
      const now = comboText(el);
      if (!el.hasAttribute("data-sjh-ph") && now && COMBO_PH.test(now)) el.setAttribute("data-sjh-ph", now);
      const ph = el.getAttribute("data-sjh-ph") || "";
      const blk = block(el);
      const sjh = prefix + "s" + (n++);
      el.setAttribute("data-sjh", sjh);
      el.setAttribute("data-sjh-combo", "1");
      let seen = [];
      try { seen = JSON.parse(el.getAttribute("data-sjh-opts") || "[]"); } catch (e) {}
      const name = ph.replace(/\s*[을를]?\s*(선택|입력)\s*(해\s*주\s*(세요|십시오)|하세요|하십시오)?[.\s]*$/, "");
      out.push({
        sjh, tag: "select", type: "select", name: el.id || "", combo: true,
        label: (own(el) || (blk ? (blk.many ? (lab(name) || around(el)) : blk.text) : (lab(name) || around(el)))).slice(0, 300),
        ph, fmt: "",
        section: [section(el), (grid(el) || {}).row, blk && blk.many ? blk.text : ""].filter(Boolean).join(" > ").slice(0, 100),
        maxlength: null, required: starred(el), value: comboEmpty(el) ? "" : now,
        // 첫 보기는 안내 글 자리(<select> 처럼). 보기는 한 번 펼쳐 본 뒤에 안다
        options: seen.length ? [ph || "선택", ...seen] : [], off: offBtn(el), gate: el.hasAttribute("data-sjh-gate"),
      });
      continue;
    }
    const type = (el.tagName === "INPUT" ? (el.type || "text") : el.tagName).toLowerCase();
    if (["hidden", "submit", "button", "reset", "image"].includes(type)) continue;
    // 비밀번호 칸은 「직접 입력」으로 보여 주려고 자리만 센다. 값은 읽지 않는다.
    // 읽기 전용 칸은 건너뛰되, 옆에 「학교검색」「자격증검색」 같은 검색 버튼이 있으면 검색으로 고르는 칸으로 읽는다
    // 꺼진 칸(disabled)도 읽는다: 「졸업 구분」 같은 앞 칸을 골라야 켜지는 화면이 많다(학교 칸). 앱이 앞 칸부터 넣으면 켜진다
    const sbtn = el.readOnly && type !== "password" ? searchBtn(el) : null;
    const pick = !sbtn && picker(el);
    if (el.readOnly && !sbtn && !pick) continue;
    // 치고 Enter 를 누르면 칸 아래에 결과 목록이 뜨는 검색 칸(「학교검색」 「키워드 입력 후 Enter로 검색」)
    const inline = !sbtn && inlineSearch(el);
    if (type !== "radio" && type !== "checkbox" && !shown(el)) continue;
    const hid = (type === "radio" || type === "checkbox") && closed(el);
    // 접힌 목록 안 보기는 하나씩 칸이 아니다. 이름이 같은 보기들은 아래에서 한 칸(목록 단추를 짚음)으로 묶고, 이름 없는 건 버린다
    if (hid && !(el.name && (type === "radio" || boxes[el.name] >= 3))) continue;
    // 고른 답을 보여 주려고 사이트가 둔 이름 없는 체크(글도 숨김)는 칸이 아니다
    if (type === "checkbox" && !el.name && !el.id && !own(el)) continue;
    const many = type === "checkbox" && el.name && boxes[el.name] >= 3;
    const blk = block(el);
    // 이름 없는 라디오(보기 글이 옆 div)는 같은 덩어리끼리 한 질문으로 묶는다
    const group = el.name || (type === "radio" && blk ? "~" + blk.id : "");
    if ((type === "radio" || many) && group && radios[group]) {
      radios[group].options.push(own(el) || optText(el));
      el.setAttribute("data-sjh", radios[group].sjh);
      continue;
    }
    const sjh = prefix + "s" + (n++);
    el.setAttribute("data-sjh", sjh);
    const f = {
      sjh, tag: el.tagName.toLowerCase(), type, name: el.name || el.id || "",
      label: (type === "radio" || many ? ((blk && blk.text) || around(el))
        : (own(el) || (blk ? (blk.many ? (lab(el.getAttribute("placeholder") || "") || around(el)) : blk.text) : around(el)))).slice(0, 300),
      ph: txt(el.getAttribute("placeholder") || ""), fmt: datefmt(el),
      section: [section(el), (grid(el) || {}).row, blk && blk.many && type !== "radio" ? blk.text : ""].filter(Boolean).join(" > ").slice(0, 100), maxlength: el.maxLength > 0 ? el.maxLength : (el.tagName === "TEXTAREA" ? counter(el) : null),
      required: !!el.required || el.getAttribute("aria-required") === "true" || starred(el),
      value: type === "password" || type === "radio" ? "" : type === "checkbox" ? (el.checked ? "체크함" : "") : (el.value || ""),
      options: [], off: !!el.disabled,
    };
    if (el.tagName === "SELECT") {
      f.options = [...el.options].map((o) => txt(o.text)).filter(Boolean);
      const sel = el.options[el.selectedIndex];
      f.value = sel && sel.index > 0 ? txt(sel.text) : "";
    }
    // 기간 두 칸이 같은 이름표를 받으면 앞·뒤를 이름표에 적는다(이름표가 칸 바로 옆에 따로 있으면 그대로)
    if (type !== "radio" && !many && !own(el)) f.label = halved(f.label, half(el)).slice(0, 300);
    if (type === "radio" || many) { f.options = [own(el) || optText(el)]; if (group) radios[group] = f; }
    if (pick) { f.picker = true; el.setAttribute("data-sjh-picker", "1"); }
    if (el.hasAttribute("data-sjh-gate")) f.gate = true;
    if (many) f.multi = true;
    if (sbtn) { f.search = btnText(sbtn).slice(0, 30) || "검색"; el.setAttribute("data-sjh-search", "1"); }
    if (inline) {
      f.search = (/검색|찾기|조회/.test(f.label) ? f.label : "검색").slice(0, 30);
      if (/^\S{1,10}(검색|찾기|조회)$/.test(f.label) || !f.label) f.label = (f.label.replace(/(검색|찾기|조회)$/, "") || around(el)).slice(0, 300);
      el.setAttribute("data-sjh-search", "inline");
    }
    out.push(f);
  }
  for (const f of out) {
    S.marks.add(f.sjh);
    const el = els(f.sjh)[0];
    f.issue = fieldIssue(el);
    if (el) fieldShapes.set(el, [f.section, f.label, f.name, f.tag, f.type, f.ph, f.fmt].join("|"));
  }
  return out;

};

S.fill = (items) => {

  const norm = (s) => (s || "").replace(/[\s\-.()·,\/]/g, "").toLowerCase();
  const res = {};
  for (const it of items) {
    const els = deep(`[data-sjh="${it.sjh}"]`);
    if (!els.length) continue;
    const el = els[0], type = (el.type || "").toLowerCase(), v = norm(it.value);
    if (isCombo(el)) continue;   // 펼침 목록은 눌러서 고른다(S.combo, 차례대로 하기에서)
    if (el.hasAttribute("data-sjh-picker")) continue;   // 달력 칸도 눌러서 고른다(S.calendar)
    if (type === "password" || type === "checkbox" || type === "file") continue;   // 앱은 절대 넣지 않는다
    if (el.disabled) { res[it.sjh] = "off"; continue; }   // 아직 꺼진 칸(앞 칸을 골라야 켜짐)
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
        const opts = [...els].map((r) => [r, norm(optText(r))]);
        const hit = (opts.find(([, l]) => l === v) || opts.find(([, l]) => v && l && (l.includes(v) || v.includes(l))) || [])[0];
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
      leave(el);   // 적고 떠난 것처럼: 칸을 떠날 때 뒤 칸을 켜는 화면(상훈명 → 수여기관·수상일자)
      res[it.sjh] = el.value === it.value ? "ok" : "cut";
    } catch (e) { res[it.sjh] = "error"; }
  }
  return res;

};

// ---------------------------------------------------------------- 길잡이: 커서·강조·말풍선
const els = (sjh) => deep(`[data-sjh="${sjh}"]`);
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
  // 말풍선은 칸을 가리지 않게: 위 → 오른쪽 → 아래 순으로 빈자리에. 칸을 누르면 숨는다(달력·목록이 펼쳐질 자리)
  const bh = bubble.offsetHeight || 48, bw = bubble.offsetWidth || 280;
  let left, top;
  if (r.top - bh - 14 > 4) { left = r.left; top = r.top - bh - 14; }
  else if (r.right + bw + 18 < innerWidth) { left = r.right + 18; top = r.top; }
  else { left = r.left; top = r.bottom + 14; }
  Object.assign(bubble.style, { left: Math.max(8, Math.min(left, innerWidth - bw - 8)) + "px", top: Math.max(4, top) + "px" });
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

// 동생이 손으로 적은 칸(앱이 넣은 값은 isTrusted 가 아니라 빠진다)을 패널에 알린다 → 이력서 항목 표에 기억.
// 비밀번호·파일·체크는 값을 읽지 않는다.
const learning = new WeakSet();
S.learn = (list) => {
  for (const sjh of list) for (const el of els(sjh)) {
    if (learning.has(el)) continue;
    const type = (el.type || "").toLowerCase();
    if (type === "password" || type === "file" || type === "checkbox" || type === "hidden") continue;
    learning.add(el);
    if (isCombo(el)) {
      // 펼침 목록은 change 가 없다: 동생이 보기를 누른 뒤 단추 글이 바뀌면 그 글을 보낸다
      let last = comboText(el);
      new MutationObserver(() => {
        const t = comboText(el);
        if (t === last) return;
        last = t;
        if (Date.now() - touched < 3000 && !comboEmpty(el)) send({ type: "sjh-typed", sjh, value: t });
      }).observe(el, { subtree: true, childList: true, characterData: true });
      continue;
    }
    el.addEventListener("change", (e) => {
      if (!e.isTrusted) return;
      let value = "";
      if (type === "radio") { if (!el.checked) return; value = (el.labels && el.labels[0] && el.labels[0].innerText) || el.value; }
      else if (el.tagName === "SELECT") value = el.selectedIndex > 0 ? el.options[el.selectedIndex].text : "";
      else value = el.value;
      if ((value || "").trim()) send({ type: "sjh-typed", sjh, value: value.trim() });
    });
  }
  return true;
};

// 칸마다 색 테두리: 파랑 = 앱이 채움, 주황 = 직접
S.mark = (list) => {
  for (const [sjh, who] of list) for (const el of els(sjh)) {
    if (!marked.has(el)) marked.set(el, [el.style.outline, el.style.outlineOffset]);
    // 원래 테두리를 칸에도 적어 둔다: 확장을 다시 불러오거나 패널이 닫혀 이 코드(marked)가 사라져도 누구든 화면만 보고 지울 수 있게
    if (!el.hasAttribute("data-sjh-mark")) el.setAttribute("data-sjh-mark", JSON.stringify([marked.get(el)[0], marked.get(el)[1]]));
    el.style.outline = "2px solid " + (who === "app" ? BLUE : ORANGE);
    el.style.outlineOffset = "2px";
  }
  return true;
};

const unwait = () => { if (stopWait) { stopWait(); stopWait = null; } };

// 지우기는 이 코드가 기억한 것(marked)이 아니라 화면에 남은 표시(data-sjh-mark·data-sjh-layer)로 한다.
// background.js 의 CLEAR 도 같은 일을 한다(확장을 다시 불러온 뒤 남은 옛 표시까지)
S.clear = () => {
  unwait();
  cancelAnimationFrame(raf);
  target = null;
  for (const [el, [o, off]] of marked) { el.style.outline = o; el.style.outlineOffset = off; el.removeAttribute("data-sjh-mark"); }
  marked.clear();
  for (const el of deep("[data-sjh-mark]")) {
    try { const [o, off] = JSON.parse(el.getAttribute("data-sjh-mark")); el.style.outline = o; el.style.outlineOffset = off; } catch (e) { el.style.outline = ""; }
    el.removeAttribute("data-sjh-mark");
  }
  for (const l of deep("[data-sjh-layer]")) l.remove();
  layer = null;
  return true;
};

// 직접 할 칸: 화면 가운데로 옮기고 짚은 뒤, 동생이 채우면 패널에 알린다.
// 비밀번호는 「채웠다」만 알리고 값은 보내지 않는다. 체크는 눌렸는지만.
S.point = (sjh, msg, step, remember) => {
  unwait();
  const group = els(sjh);
  let el = group[0];
  if (!el) return false;
  // 접힌 목록 안 보기(숨은 체크)는 보이는 목록 단추 쪽을 짚는다
  const anchor = (() => { let a = el; while (a && a !== document.body && !visible(a)) a = a.parentElement; return a || el; })();
  ensure();
  anchor.scrollIntoView({ block: "center", behavior: "smooth" });
  target = anchor;
  ring.style.display = "block";
  bubble.style.display = "block";
  bubble.textContent = msg;
  cancelAnimationFrame(raf);
  raf = requestAnimationFrame(place);
  setTimeout(() => moveCursor(anchor), 350);
  // 칸을 누르면 말풍선·커서를 치운다(달력·검색 창이 그 자리에 뜬다)
  const hide = () => { bubble.style.display = "none"; cursor.style.left = "-40px"; cursor.style.top = "-40px"; };
  for (const g of group) { g.addEventListener("focus", hide, { once: true }); g.addEventListener("mousedown", hide, { once: true }); }
  const type = (el.type || "").toLowerCase();
  const done = () => {
    if (type === "checkbox") return group.some((g) => g.checked);
    if (type === "radio" || el.tagName === "SELECT" || isCombo(el)) return answered(el);   // 「작성안함」·「선택」은 안 고른 것
    return (el.value || "").trim().length > 0;
  };
  const on = () => {
    if (!done()) return;
    let value = "";
    if (remember && type !== "password" && type !== "file") {
      if (type === "radio") { const r = group.find((x) => x.checked); value = (r && ((r.labels && r.labels[0] && r.labels[0].innerText) || r.value)) || ""; }
      else if (el.tagName === "SELECT") value = el.options[el.selectedIndex].text;
      else if (isCombo(el)) value = comboText(el);
      else value = el.value;
    }
    unwait();
    send({ type: "sjh-done", sjh, step, value: (value || "").trim() });
  };
  const evs = type === "checkbox" || type === "radio" || el.tagName === "SELECT" || type === "file" ? ["change"] : ["change", "blur"];
  if (isCombo(el)) {
    const mo = new MutationObserver(() => setTimeout(on, 50));
    mo.observe(el, { subtree: true, childList: true, characterData: true });
    stopWait = () => mo.disconnect();
  } else {
    for (const g of group) for (const e of evs) g.addEventListener(e, on);
    stopWait = () => { for (const g of group) for (const e of evs) g.removeEventListener(e, on); };
  }
  if (done()) setTimeout(on, 600);   // 앞에서 이미 한 칸(예: 켜지기를 기다리며 고른 「졸업 구분」)은 바로 넘어간다
  return true;
};

// 앞 칸을 골라야 켜지는 칸: 이 칸보다 앞에 있는, 아직 안 고른 라디오·목록 칸(「졸업 구분」 같은)을 찾는다.
const NONE_RE = /^(선택|작성\s*안\s*함|해당\s*없음|없음|-+)$/;
const optText = (r) => ((r.labels && r.labels[0] && r.labels[0].innerText)
  || (r.nextSibling && r.nextSibling.nodeType === 3 && r.nextSibling.textContent.trim())
  || (r.nextElementSibling && !r.nextElementSibling.matches("input,select,textarea") && r.nextElementSibling.innerText) || r.value || "").trim();
const answered = (c) => {
  if (isCombo(c)) return !comboEmpty(c);
  if ((c.type || "").toLowerCase() === "radio") {
    const g = c.name ? [...c.getRootNode().querySelectorAll(`input[type=radio][name="${CSS.escape(c.name)}"]`)] : [c];
    const on = g.find((r) => r.checked);
    return !!on && !!(on.value || "").trim() && !NONE_RE.test(optText(on));   // 「작성안함」이 골라져 있으면 안 고른 것
  }
  if (c.tagName === "SELECT") return c.selectedIndex > 0 && !!(c.value || "").trim();
  return true;
};
// 켜는 앞 칸은 같은 묶음(제목 하나 아래) 안에서만 찾는다: 「수상일자」를 켜는 칸이 위 「컴퓨터활용」 목록일 수는 없다
const HEADS = "h1,h2,h3,h4,h5,h6,legend";
const sameBlock = (a, b) => {
  let p = a.parentElement;
  while (p && !p.contains(b)) p = p.parentElement;
  return !!p && p.querySelectorAll(HEADS).length <= 1;
};
const controller = (el) => {
  const all = deep("input[type=radio], select, input, textarea, [data-sjh-combo]");
  const at = all.indexOf(el);
  const back = [];
  for (let i = at - 1, n = 0; i >= 0 && n < 14; i--, n++) if (!all[i].disabled && visible(all[i]) && sameBlock(all[i], el)) back.push(all[i]);
  // 학교를 검색해 골라야 켜지는 칸(만점기준 …)이 많다: 앞에 아직 안 고른 검색 칸이 있으면 그게 먼저
  const search = back.find((c) => c.getAttribute("data-sjh-search") && !(c.value || "").trim());
  if (search) return search;
  return back.find((c) => ((c.type || "").toLowerCase() === "radio" || c.tagName === "SELECT" || isCombo(c)) && !answered(c)) || null;
};
const offBtn = (b) => !!b && (b.disabled || b.getAttribute("aria-disabled") === "true" || /(^|[\s_-])disabled?($|[\s_-])/i.test(b.className || ""));

// 꺼진 칸이 켜지기를 기다린다: 켜는 앞 칸을 짚고, 동생이 고르면(또는 칸이 켜지면) 돌아온다.
S.waitOn = async (sjh, msg) => {
  unwait();
  const el = els(sjh)[0];
  if (!el) return false;
  const ctrl = controller(el);
  const spot = ctrl || el;
  ensure();
  spot.scrollIntoView({ block: "center", behavior: "smooth" });
  target = spot;
  ring.style.display = "block";
  bubble.style.display = "block";
  bubble.textContent = msg;
  cancelAnimationFrame(raf);
  raf = requestAnimationFrame(place);
  setTimeout(() => moveCursor(spot), 350);
  let stop = false;
  stopWait = () => { stop = true; };
  const ready = () => stop || (ctrl ? answered(ctrl) : !el.disabled && !offBtn(searchBtn(el)));
  const ok = await until(ready, 15 * 60 * 1000);
  ring.style.display = "none";
  bubble.style.display = "none";
  await sleep(500);   // 고른 뒤 칸이 켜지는 시간
  return !!ok && !stop;
};

// ---------------------------------------------------------------- 화면에 실제로 보이는 것만 다루기
// 사람 손이 먼저: 앱이 채우는 동안 동생이 화면을 누르거나 타자를 치면 그 자리에서 멈춘다(앱이 누른 건 isTrusted 가 아니다).
// 멈춘 뒤엔 패널에서 「이어서 채우기」를 눌러야만 다시 움직인다
let running = false, halt = "";
const human = (e) => { if (e.isTrusted) touched = Date.now(); if (running && e.isTrusted && !(layer && layer.contains(e.target))) halt = "human"; };
let touched = 0;   // 동생이 마지막으로 화면을 누르거나 친 때(펼침 목록에서 고른 값을 기억하려고)
for (const t of ["pointerdown", "keydown", "touchstart"]) document.addEventListener(t, human, true);
S.halt = () => { if (running) halt = "panel"; return true; };

// 창(모달)이 떠 있나: 사이트가 띄운 창·덮개가 칸을 가리거나, 칸과 상관없는 창이 화면 위에 떠 있으면 그 창.
// 칸 가운데를 브라우저에 직접 물어(elementFromPoint) 사람이 보는 맨 위 것을 본다. 앱의 커서·말풍선 층은 누름이 지나가서 안 걸린다
const fixedUp = (p) => { for (let i = 0; p && i < 4 && p !== document.body; i++, p = p.parentElement) if (getComputedStyle(p).position === "fixed") return true; return false; };
const isOverlay = (p) => {
  if (!p || p === document.body || p === document.documentElement || !visible(p)) return false;
  const r = p.getBoundingClientRect(), big = r.width * r.height > innerWidth * innerHeight * 0.05;
  if (p.matches("dialog[open],[aria-modal=true],[role=dialog],[role=alertdialog]")) return big;
  return big && fixedUp(p) && (p.matches(POP) || r.width * r.height > innerWidth * innerHeight * 0.2);
};
const shownBox = (el) => { let a = el; while (a && a !== document.body && !visible(a)) a = a.parentElement; return a || el; };
const coverOf = (el) => {
  const a = shownBox(el), r = a.getBoundingClientRect();
  const x = r.left + Math.min(12, r.width / 2), y = r.top + r.height / 2;
  if (x < 0 || y < 0 || x >= innerWidth || y >= innerHeight) return null;
  const h = document.elementFromPoint(x, y);
  if (!h || a.contains(h) || h.contains(a)) return null;
  for (let p = h; p && p !== document.body; p = p.parentElement) { if (p.contains(a)) return null; if (isOverlay(p)) return p; }
  return null;
};
const openPop = (el) => [...document.querySelectorAll(`dialog[open],[aria-modal=true],[role=dialog],[role=alertdialog],${POP}`)]
  .find((d) => !d.contains(el) && !(layer && layer.contains(d)) && isOverlay(d)) || null;
S.blocked = (sjh) => { const el = els(sjh)[0]; return !!el && !!(coverOf(el) || openPop(el)); };

// 넣은 값이 남았나 잠깐 뒤에 본다(달력·글자 틀이 지우거나 바꾸는 화면). 날짜는 다른 모양으로 한 번 더 넣어 보고, 먹힌 모양을 돌려줘 사이트별로 기억한다
const DATE_V = /^(\d{4})[.\-\/]?(\d{2})(?:[.\-\/]?(\d{2}))?$/;
const DATE_FMTS = { dot: (y, m, d) => [y, m, d].filter(Boolean).join("."), dash: (y, m, d) => [y, m, d].filter(Boolean).join("-"),
  slash: (y, m, d) => [y, m, d].filter(Boolean).join("/"), compact: (y, m, d) => y + m + (d || "") };
const digits = (v) => (v || "").replace(/\D/g, "");
const stuck = (el, v) => { const now = el.value || ""; return !!now.trim() && (now === v || (digits(v).length >= 4 && digits(now) === digits(v))); };
const tipKey = (el) => {
  // 값은 열쇠에도 저장 내용에도 넣지 않는다. 같은 사이트의 다른 날짜 칸은 구분한다.
  const shape = (fieldShapes.get(el) || [el.name || el.id || "", el.tagName, el.type].join("|"))
    + "|" + (el.getAttribute("pattern") || "");
  let h = 2166136261;
  for (const ch of shape) h = Math.imul(h ^ ch.charCodeAt(0), 16777619);
  return "date:" + (h >>> 0).toString(16).padStart(8, "0");
};
const tryDates = async (el, it, tips) => {
  const m = DATE_V.exec((it.value || "").trim());
  if (!m || el.tagName === "SELECT" || (el.type || "").toLowerCase() === "radio") return null;
  const [, y, mo, d] = m;
  const order = [tips && tips[tipKey(el)], "dot", "dash", "compact", "slash"].filter((k, i, a) => k && DATE_FMTS[k] && a.indexOf(k) === i);
  for (const k of order) {
    const v = DATE_FMTS[k](y, mo, d);
    if (v === it.value) continue;
    setVal(el, v); el.blur(); leave(el);
    await sleep(300);
    if (stuck(el, v) && !fieldIssue(el)) return k;
  }
  return null;
};

// 앱이 채울 칸: 커서를 옮기며 화면 순서대로 하나씩 넣는다.
// stop(차례대로 하기): 꺼진 칸을 만났는데 그 앞에 안 고른 구분 칸(학위·졸업 구분 …)이 있으면 거기서 멈추고
// 그 칸과 뒤 칸을 「off」·「later」로 돌려준다 → 패널이 구분 칸부터 짚고, 고르면 이어서 채운다(뒤 칸을 먼저 훑지 않는다).
const inView = (el) => { const r = el.getBoundingClientRect(); return r.top >= 60 && r.bottom <= innerHeight - 60; };
// 이번에 먹힌 요령(날짜 모양 …): 패널이 fillSteps 뒤에 받아 사이트별로 기억한다
const learned = {};
S.tips = () => Object.fromEntries(Object.entries(learned).map(([key, x]) =>
  [key, x && x.el.isConnected && stuck(x.el, x.value) && !fieldIssue(x.el) ? x.format : null]));
S.dialogs = () => { try { return JSON.parse(document.documentElement.dataset.sjhDlg || "[]"); } catch (e) { return []; } };
S.fillSteps = async (items, stop, tips) => {
  ensure();
  ring.style.display = "none";
  bubble.style.display = "none";
  target = null;
  const res = {};
  running = true; halt = "";
  const H = document.documentElement;
  H.dataset.sjhRun = "1"; H.dataset.sjhDlg = "[]";
  const asked = () => JSON.parse(H.dataset.sjhDlg || "[]").some(([k]) => k === "confirm");
  for (const k of Object.keys(learned)) delete learned[k];
  try {
  let changed = true;   // 바로 앞에서 라디오·목록을 골랐음(그게 뒤 칸을 켤 수 있다). 처음 칸은 동생이 막 고른 뒤일 수 있다
  for (let i = 0; i < items.length; i++) {
    const it = items[i], el = els(it.sjh)[0];
    if (!el) continue;
    // 동생이 손을 댔거나 창이 떠 있으면 이 칸부터 멈춘다(뒤 칸은 그대로 남김). 창 위에서 계속 누르지 않는다
    if (asked()) halt = "confirm";   // 사이트가 confirm 으로 물었다: 앱이 정하지 않고 멈춘다
    if (halt) { for (const rest of items.slice(i)) res[rest.sjh] = halt; break; }
    // 사이트 창이 떠 있으면 그 창 밖 칸은 건너뛰고(가려짐) 창 안 칸만 넣는다. 창을 닫으면 「이어서 채우기」로 남은 칸을
    if (openPop(el)) { res[it.sjh] = "blocked"; continue; }
    const search = el.getAttribute("data-sjh-search");
    const combo = isCombo(el);
    const isOff = () => el.disabled || (combo && offBtn(el)) || (search === "1" && offBtn(searchBtn(el)));
    if (isOff() && changed) await until(() => !isOff(), 1500);   // 바로 앞에서 고른 칸이 이 칸을 켜는 데 걸리는 시간
    // 칸 밖(바탕)을 눌러야 앞 칸 값을 확인하고 뒤 칸을 켜는 화면(학교·평점 → 만점기준)이 있다: 바탕을 한 번 누르고 잠깐 본다
    if (isOff()) { settle(); await until(() => !isOff(), 800); }
    if (isOff()) {
      // 아직 꺼져 있음: 켜는 구분 칸이 앞에 있으면 기다릴 칸(off), 없으면 직접 할 칸(dead). 화면은 그쪽으로 옮기지 않는다
      const gate = controller(el);
      res[it.sjh] = gate ? "off" : "dead";
      if (gate && stop) { for (const rest of items.slice(i + 1)) res[rest.sjh] = "later"; break; }
      continue;
    }
    if (!inView(el)) el.scrollIntoView({ block: "center" });
    if (coverOf(el)) { res[it.sjh] = "blocked"; continue; }
    await moveCursor(el);
    if (halt) { for (const rest of items.slice(i)) res[rest.sjh] = halt; break; }
    if (search === "1") {
      res[it.sjh] = await S.pick(it.sjh, it.value, it.hint);
      if (["nopopup", "none"].includes(res[it.sjh]) && controller(el)) res[it.sjh] = "off";
    } else if (search === "inline") res[it.sjh] = await S.pickInline(it.sjh, it.value, it.hint);
    else if (combo) res[it.sjh] = comboEmpty(el) ? await S.combo(it.sjh, it.value) : "ok";
    else if (el.hasAttribute("data-sjh-picker")) res[it.sjh] = el.value ? "ok" : await S.calendar(it.sjh, it.value);
    else {
      Object.assign(res, S.fill([it]));
      if (res[it.sjh] === "ok" && el.tagName !== "SELECT" && (el.type || "").toLowerCase() !== "radio") {
        await sleep(250);   // 넣은 값이 남았나: 달력·글자 틀이 지운 화면이면 날짜를 다른 모양으로
        if (!stuck(el, it.value)) {
          const k = await tryDates(el, it, tips);
          if (k) learned[tipKey(el)] = { el, value: el.value, format: k }; else { learned[tipKey(el)] = null; res[it.sjh] = "gone"; }
        } else if (DATE_V.test((it.value || "").trim())) {
          const k = Object.keys(DATE_FMTS).find((f) => DATE_FMTS[f](...DATE_V.exec(it.value.trim()).slice(1)) === it.value.trim());
          if (k) learned[tipKey(el)] = { el, value: el.value, format: k };
        }
      }
    }
    if (res[it.sjh] === "ok") res[it.sjh] = fieldIssue(el) || "ok";
    if (res[it.sjh] === "off" && stop) { for (const rest of items.slice(i + 1)) res[rest.sjh] = "later"; break; }
    changed = ((el.type || "").toLowerCase() === "radio" || el.tagName === "SELECT" || combo) && res[it.sjh] === "ok";
    if (changed) await sleep(150);   // 고르면 다른 칸이 켜지는 화면
    else if (res[it.sjh] === "ok" && search) changed = true;   // 학교를 고르면 소재지 칸이 켜지는 화면
    S.mark([[it.sjh, res[it.sjh] === "ok" ? "app" : "me"]]);
  }
  } finally { running = false; delete H.dataset.sjhRun; }
  if (!halt) settle();   // 다 넣고 멈추기 전에 빈 바탕을 한 번 누른 것처럼(동생이 손댄 때는 건드리지 않음)
  return res;
};

// 검색 창으로 고르는 칸(학교·자격증 …): 검색 버튼을 누르고, 뜬 창의 검색 칸에 이름을 넣어 검색한 뒤
// 이름이 똑같은 결과가 하나면 그걸 고른다. 여러 개·없음·창이 안 뜸이면 고르지 않고 알려 준다.
// 같은 화면 안에 뜨는 창만 다룬다(새 창으로 열리면 직접).
const sleep = (ms) => new Promise((ok) => setTimeout(ok, ms));
const visible = (e) => { const r = e.getBoundingClientRect(), s = getComputedStyle(e); return r.width > 0 && r.height > 0 && s.visibility !== "hidden" && s.display !== "none"; };
const nq = (s) => (s || "").replace(/[\s()（）·.\-]/g, "").replace(/선택$/, "").toLowerCase();
const until = async (fn, ms = 4000) => { for (let t = 0; t < ms; t += 200) { if (running && halt) return null; const v = fn(); if (v) return v; await sleep(200); } return null; };
const setVal = (el, v) => {
  const proto = el.tagName === "TEXTAREA" ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
  el.focus();
  Object.getOwnPropertyDescriptor(proto, "value").set.call(el, v);
  el.dispatchEvent(new Event("input", { bubbles: true }));
  el.dispatchEvent(new Event("change", { bubbles: true }));
};
// 빈 바탕 한 번 누르기: 커서가 있던 칸을 놓고(blur·focusout), 페이지 바탕(body)에 누름 신호만 보낸다.
// 바탕에는 버튼·링크가 없어서 무엇을 누르거나 내지 않는다. 사이트가 「칸 밖을 누르면」 값을 확인하는 화면이 많다
// 칸을 놓은 신호(blur·focusout). 패널을 누르고 있으면 페이지 창에 초점이 없어 el.blur() 만으로는 신호가 안 가서 직접 보낸다.
// 「상훈명」을 적고 칸을 떠나야 수여기관·수상일자가 켜지는 화면 때문
const leave = (el) => {
  if (!el || !document.documentElement.contains(el) || document.hasFocus()) return;   // 창에 초점이 있으면 el.blur() 가 이미 보냈다
  el.dispatchEvent(new FocusEvent("blur", { bubbles: false }));
  el.dispatchEvent(new FocusEvent("focusout", { bubbles: true }));
};
const settle = () => {
  const a = document.activeElement;
  if (a && a !== document.body && typeof a.blur === "function") a.blur();
  if (a && a !== document.body) leave(a);
  const x = 2, y = Math.max(2, window.innerHeight - 2);
  for (const t of ["pointerdown", "mousedown", "pointerup", "mouseup", "click"]) {
    const E = t.startsWith("pointer") && window.PointerEvent ? PointerEvent : MouseEvent;
    document.body.dispatchEvent(new E(t, { bubbles: true, cancelable: true, view: window, clientX: x, clientY: y }));
  }
};
S.settle = settle;
const POP = "[role=dialog],[aria-modal=true],.modal,.popup,.layer,[class*=modal],[class*=popup],[class*=Popup],[class*=layer],[class*=dialog]";

// 검색 창은 칸 하나에 한 번만 연다. 이미 창이 떠 있으면 열지 않고, 못 고르면 앱이 연 창은 닫아 두고 동생에게 넘긴다(창이 겹치지 않게)
const picked = new WeakMap();   // 칸 → 이미 찾아본 이름들(같은 이름으로는 창을 또 열지 않는다)
const closeIn = (pop) => {
  const x = [...pop.querySelectorAll("button, a, [role=button], input[type=button]")]
    .find((b) => visible(b) && /^(닫기|취소|close|×|x|✕)$/i.test(btnText(b) || b.getAttribute("aria-label") || ""));
  if (x) x.click();
  return !!x;
};
S.pick = async (sjh, query, hint) => {
  const el = els(sjh)[0];
  if (!el || !query) return "none";
  const btn = searchBtn(el);
  if (!btn) return "nopopup";
  const tried = picked.get(el) || new Set();
  if (tried.has(query)) return "nopopup";
  if (openPop(el)) return "blocked";
  picked.set(el, tried.add(query));
  const res = await pickIn(el, btn, query, hint);
  if (res !== "ok" && res !== "picked" && res !== "nopopup") {
    const pop = openPop(el);
    if (pop && !popsBefore.has(pop)) { closeIn(pop); await sleep(300); }
  }
  return res;
};
let popsBefore = new Set();
const pickIn = async (el, btn, query, hint) => {
  popsBefore = new Set([...document.querySelectorAll(`dialog[open],[aria-modal=true],[role=dialog],${POP}`)].filter(visible));
  const before = new Set([...document.querySelectorAll("input")].filter(visible));
  btn.click();
  const box = await until(() => [...document.querySelectorAll("input[type=text], input[type=search], input:not([type])")]
    .find((i) => visible(i) && !before.has(i) && !i.readOnly && !i.disabled));
  if (!box) return "nopopup";
  const pop = box.closest(POP) || box.parentElement.parentElement.parentElement || document.body;
  setVal(box, query);
  const go = [...pop.querySelectorAll("button, a, input[type=button], input[type=submit], [role=button]")]
    .find((b) => b !== btn && visible(b) && /검색|조회|search/i.test(btnText(b)));
  if (go) go.click();
  else for (const t of ["keydown", "keypress", "keyup"]) box.dispatchEvent(new KeyboardEvent(t, { key: "Enter", code: "Enter", keyCode: 13, which: 13, bubbles: true }));
  const q = nq(query);
  const cands = () => {
    const seen = new Set(), out = [];
    for (const c of pop.querySelectorAll("tr, li, a, button, [onclick], [role=option]")) {
      if (c === go || c === btn || c.contains(box) || !visible(c)) continue;
      const row = c.closest("tr, li, [role=option]") || c;
      if (seen.has(row)) continue;
      const cells = row.tagName === "TR" ? [...row.cells].map((x) => nq(x.innerText)) : [nq(row.innerText)];
      if (!cells.some((x) => x.includes(q))) continue;
      seen.add(row);
      // full: 줄 글(또는 칸 하나)이 이름과 똑같음. part: 줄 안 굵은 글·title 만 같음(검색어를 굵게 칠한 「성신여자대학교 문화산업예술대학원」도 여기 든다)
      out.push({ row, full: cells.some((x) => x === q) || [row, ...row.querySelectorAll("[title]")].some((x) => nq(x.title) === q),
                 exact: [...row.querySelectorAll("strong, b, span, em, mark")].some((x) => nq(x.innerText) === q) });
    }
    return out.length ? out : null;
  };
  const found = await until(cands, 5000);
  if (!found) return "none";
  const one = choose(found, hint);
  if (!one) return "many";
  const hit = [...one.row.querySelectorAll("a, button, input[type=button], [onclick]")].find((b) => /선택|확인/.test(btnText(b)))
    || one.row.querySelector("a, button, [onclick]") || one.row;
  hit.click();
  await sleep(500);
  const ok = [...pop.querySelectorAll("button, a, input[type=button]")].find((b) => visible(b) && /^(확인|선택|적용)$/.test(btnText(b)));
  if (ok && !(el.value || "").trim()) { ok.click(); await sleep(400); }
  return (el.value || "").trim() ? "ok" : "picked";
};

// 결과 중 하나 고르기: 이름과 똑같은 줄 → 굵은 글이 똑같은 줄 → 하나뿐인 줄.
// 그래도 여럿(OPIc(영어)·OPIc(일본어)·OPIc(영어) - 2년이상 직접등록)이면 같은 줄의 다른 값(언어 「영어」)이 든 줄로 좁히고,
// 남은 줄이 모두 가장 짧은 줄 뒤에 말만 붙인 것이면 그 짧은 줄(기본 항목)을 고른다
const choose = (found, hint) => {
  const full = found.filter((x) => x.full), exact = found.filter((x) => x.exact);
  if (full.length === 1) return full[0];
  if (!full.length && exact.length === 1) return exact[0];
  if (found.length === 1) return found[0];
  let left = full.length ? full : found;
  const words = (hint || []).map(nq).filter((w) => w.length >= 2);
  for (const w of words) { const m = left.filter((x) => nq(x.row.innerText).includes(w)); if (m.length) left = m; }
  if (left.length === 1) return left[0];
  if (!words.length || left.length === found.length) return null;   // 가릴 값이 없으면 고르지 않고 묻는다
  const txt = (x) => nq(x.row.title || x.row.innerText);
  const base = left.reduce((a, b) => (txt(b).length < txt(a).length ? b : a));
  return left.every((x) => x === base || txt(x).startsWith(txt(base))) ? base : null;
};

// 치고 Enter 를 누르면 칸 아래에 결과 목록이 뜨는 검색 칸: 이름을 넣고 검색해서, 이름이 똑같은 결과가 하나면 고른다
const enter = (box) => {
  for (const t of ["keydown", "keypress", "keyup"]) {
    const e = new KeyboardEvent(t, { key: "Enter", code: "Enter", keyCode: 13, which: 13, bubbles: true, cancelable: true });
    for (const k of ["keyCode", "which"]) { try { Object.defineProperty(e, k, { get: () => 13 }); } catch (x) {} }
    box.dispatchEvent(e);
  }
};
S.pickInline = async (sjh, query, hint) => {
  const el = els(sjh)[0];
  if (!el || !query) return "none";
  if (el.disabled) return "off";
  const near = () => { let p = el.parentElement; for (let i = 0; i < 4 && p; i++, p = p.parentElement) if (p.querySelectorAll("li, tr, a, button, [role=option]").length) return p; return el.parentElement; };
  const before = new Set([...document.querySelectorAll("li, tr, a, button, [role=option], [onclick]")].filter(visible));
  setVal(el, query);
  enter(el);
  const q = nq(query);
  const cands = () => {
    const pool = new Set([...near().querySelectorAll("li, tr, a, button, [role=option], [onclick]")]);
    for (const d of document.querySelectorAll(POP)) if (visible(d)) for (const c of d.querySelectorAll("li, tr, a, button, [role=option], [onclick]")) pool.add(c);
    const seen = new Set(), out = [];
    for (const c of pool) {
      if (before.has(c) || c.contains(el) || !visible(c)) continue;
      const row = c.closest("tr, li, [role=option]") || c;
      if (seen.has(row)) continue;
      const cells = row.tagName === "TR" ? [...row.cells].map((x) => nq(x.innerText)) : [nq(row.innerText)];
      if (!cells.some((x) => x.includes(q))) continue;
      seen.add(row);
      // full: 줄 글(또는 칸 하나)이 이름과 똑같음. part: 줄 안 굵은 글·title 만 같음(검색어를 굵게 칠한 「성신여자대학교 문화산업예술대학원」도 여기 든다)
      out.push({ row, full: cells.some((x) => x === q) || [row, ...row.querySelectorAll("[title]")].some((x) => nq(x.title) === q),
                 exact: [...row.querySelectorAll("strong, b, span, em, mark")].some((x) => nq(x.innerText) === q) });
    }
    return out.length ? out : null;
  };
  const found = await until(cands, 5000);
  if (!found) return "none";
  const one = choose(found, hint);
  if (!one) return "many";
  const hit = [...one.row.querySelectorAll("a, button, [onclick]")].find((b) => /선택|확인/.test(btnText(b))) || one.row.querySelector("a, button, [onclick]") || one.row;
  hit.click();
  await sleep(500);
  return visible(one.row) && document.documentElement.contains(one.row) ? "picked" : "ok";
};

// 「+」(추가) 버튼으로 줄 더 만들기: 장부에 자격증·수상·컴퓨터활용 … 줄이 화면 줄보다 많으면 그만큼 누른다.
// 칸이 든 묶음(제목 하나 아래) 안의 마지막 추가 버튼을 누르고, 그 이름(award[1].…)의 줄이 늘었는지 본다. 안 늘면 멈춘다(최대 건수)
// 「+」「추가」「+ 경력 추가」「자격증 추가하기」「Add」. 「추가 질문」처럼 추가가 앞에 오는 글은 아니다
// 사이트가 만든 펼침 목록 고르기: 단추를 누르고, 새로 뜬 보기 목록에서 같은 글(없으면 한쪽이 다른 쪽을 품는 보기 하나)을 누른다.
// 맞는 보기가 없으면 목록을 닫고 「nomatch」. 본 보기 글은 단추에 남겨(data-sjh-opts) 다음 읽기 때 앱이 보기 중에서 고를 수 있게 한다
const press = (el) => {
  const r = el.getBoundingClientRect(), x = r.left + r.width / 2, y = r.top + r.height / 2;
  for (const t of ["pointerover", "mouseover", "pointerdown", "mousedown", "pointerup", "mouseup", "click"]) {
    const E = t.startsWith("pointer") && window.PointerEvent ? PointerEvent : MouseEvent;
    el.dispatchEvent(new E(t, { bubbles: true, cancelable: true, view: window, clientX: x, clientY: y, button: 0 }));
  }
};
const menus = () => [...document.querySelectorAll(MENU)].filter((m) => visible(m) && !/hidden/i.test(typeof m.className === "string" ? m.className : ""));
const ITEM = "[role=option],[role=menuitem],[role=menuitemradio],.ant-select-item-option,.ant-dropdown-menu-item,li";
const choices = (menu) => {
  const all = [...menu.querySelectorAll(ITEM)].filter((o) => visible(o) && !o.querySelector(ITEM));
  return all.filter((o) => o.getAttribute("aria-disabled") !== "true" && !/(^|[\s_-])disabled?($|[\s_-])/i.test(typeof o.className === "string" ? o.className : ""))
    .map((o) => [o, (o.innerText || "").replace(/\s+/g, " ").trim()]).filter(([, t]) => t);
};
const closeMenu = async (el, menu) => {
  for (const t of [document.activeElement || document.body, el]) t.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", code: "Escape", keyCode: 27, bubbles: true }));
  await sleep(150);
  if (document.documentElement.contains(menu) && visible(menu) && !/hidden/i.test(menu.className || "")) press(el);
  await sleep(150);
};
S.combo = async (sjh, value) => {
  const el = els(sjh)[0];
  if (!el || !value) return "none";
  const before = new Set(menus());
  const ctl = el.getAttribute("aria-controls") || (el.querySelector("[aria-controls]") || { getAttribute: () => "" }).getAttribute("aria-controls");
  press(el);
  const menu = await until(() => {
    const own = ctl && document.getElementById(ctl);
    if (own && visible(own)) return own.closest(MENU) || own;
    return menus().find((m) => !before.has(m)) || null;
  }, 2000) || (() => {   // 앞서 닫지 못한 목록이 이 칸 바로 아래 그대로 떠 있으면 그것
    const r = el.getBoundingClientRect();
    return [...before].find((m) => { const q = m.getBoundingClientRect(); return visible(m) && Math.abs(q.top - r.bottom) < 60 && Math.abs(q.left - r.left) < 200; }) || null;
  })();
  if (!menu) return "nopopup";
  await sleep(100);   // 보기가 다 그려질 때까지
  const opts = choices(menu);
  el.setAttribute("data-sjh-opts", JSON.stringify(opts.map(([, t]) => t).slice(0, 200)));
  const n = (s) => (s || "").replace(/[\s\-.()·,\/]/g, "").toLowerCase(), v = n(value);
  const hit = opts.find(([, t]) => n(t) === v)
    || (() => { const part = opts.filter(([, t]) => v && n(t) && (n(t).includes(v) || v.includes(n(t)))); return part.length === 1 ? part[0] : null; })();
  if (!hit) { await closeMenu(el, menu); return "nomatch"; }
  press(hit[0]);
  const ok = await until(() => !comboEmpty(el) && n(comboText(el)).includes(n(hit[1])), 1500);
  if (document.documentElement.contains(menu) && visible(menu) && !/hidden/i.test(menu.className || "")) await closeMenu(el, menu);
  return ok ? "ok" : "gone";
};

// 달력 칸 고르기(antd DatePicker 꼴): 칸을 눌러 뜬 달력에서 연도 → 월 → 일 칸을 차례로 누른다.
// 달력 칸에는 날짜가 title 로 붙어 있다(일 2000-01-15, 월 2000-01, 연 2000). 찾는 칸이 안 보이면 연도 단추로 올라가
// 연도 목록을 앞뒤(«·»)로 넘긴다. 월만 고르는 달력은 월을 누르면 끝난다. 일이 없는 값(2023-07)으로 일 달력을 만나면 지어 넣지 않는다.
// 무엇이든 안 되면 달력을 닫고 「nomatch」·「nopopup」: 패널이 「달력에서 직접 골라 주세요」로 짚는다
const PICKER_POP = ".ant-picker-dropdown,[class*=picker-dropdown],[class*=Picker-dropdown],[class*=picker-popup],[class*=Picker-popup]";
const pops = () => [...document.querySelectorAll(PICKER_POP)].filter((p) => visible(p) && !/hidden/i.test(typeof p.className === "string" ? p.className : "")
  && !(p.parentElement && p.parentElement.closest(PICKER_POP)) && p.querySelector("td[title], [class*=cell][title]"));
S.calendar = async (sjh, value) => {
  const el = els(sjh)[0];
  const m = /(\d{4})\D{0,3}(\d{1,2})(?:\D{0,3}(\d{1,2}))?/.exec(value || "");
  if (!el || !m) return "none";
  const y = m[1], mo = m[2].padStart(2, "0"), d = m[3] ? m[3].padStart(2, "0") : "";
  const ym = `${y}-${mo}`, ymd = d ? `${ym}-${d}` : "";
  const before = new Set(pops());
  el.focus();
  press(el);
  const pop = await until(() => pops().find((p) => !before.has(p)) || pops()[0] || null, 2000);
  if (!pop) return "nopopup";
  const close = async () => {
    for (const t of [el, document.activeElement || document.body]) t.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", code: "Escape", keyCode: 27, bubbles: true }));
    await sleep(150);
    if (visible(pop) && !/hidden/i.test(pop.className || "")) settle();
    await sleep(100);
  };
  const off = (c) => /disabled/i.test(c.className || "") || c.getAttribute("aria-disabled") === "true";
  const btn = (re) => [...pop.querySelectorAll("button, [role=button], a")].find((b) => visible(b) && re.test(typeof b.className === "string" ? b.className : ""));
  const shownOk = () => { const v = (el.value || "").replace(/\D/g, ""); return v.startsWith(y + mo) && (!d || v.slice(6, 8) === d) ? "ok" : null; };
  for (let step = 0; step < 40; step++) {
    if (running && halt) { await close(); return halt; }
    if (!visible(pop) || /hidden/i.test(pop.className || "")) break;   // 다 골라서 닫혔다
    const cells = [...pop.querySelectorAll("td[title], [class*=cell][title]")].filter((c) => visible(c) && !off(c));
    const by = (t) => cells.filter((c) => c.title === t).sort((a, b) => /in-view/.test(b.className) - /in-view/.test(a.className))[0];
    const kind = cells.some((c) => /^\d{4}-\d{2}-\d{2}$/.test(c.title)) ? "date" : cells.some((c) => /^\d{4}-\d{2}$/.test(c.title)) ? "month"
      : cells.some((c) => /^\d{4}$/.test(c.title)) ? "year" : "";
    let hit = null;
    if (kind === "date") {
      if (!d) break;   // 일이 없는 값: 1일로 지어 넣지 않는다
      hit = by(ymd) || btn(/year-btn/) || btn(/month-btn/);
    } else if (kind === "month") hit = by(ym) || btn(/year-btn|decade-btn/);
    else if (kind === "year") {
      hit = by(y);
      if (!hit) {
        const ys = cells.map((c) => +c.title).filter(Boolean);
        hit = +y < Math.min(...ys) ? btn(/super-prev/) || btn(/prev/) : btn(/super-next/) || btn(/next/);
      }
    }
    if (!hit) break;
    press(hit);
    await sleep(150);
    if (shownOk()) break;
  }
  const ok = await until(shownOk, 1000);
  if (visible(pop) && !/hidden/i.test(pop.className || "")) await close();
  leave(el);
  return ok ? "ok" : "nomatch";
};

const ADD_RE = /^\s*[+＋]?\s*(?:[가-힣A-Za-z]{1,8}\s*)?(?:추가(?:하기)?|더\s*하기|add(?:\s+more)?)\s*[+＋]?\s*$|^\s*[+＋]\s*$/i;
const isAdd = (b) => /(^|[\s_-])(btn-?add|add-?btn|add)($|[\s_-])/i.test(typeof b.className === "string" ? b.className : "")
  || ADD_RE.test(btnText(b));
S.addRows = async (sjh, n, prefix) => {
  const el = els(sjh)[0];
  if (!el || !(n > 0)) return 0;
  // 칸 name 이 없는 화면(React 지원서): 그 칸이 든 묶음(제목 하나 아래) 안의 같은 이름표 칸 수로 줄을 센다
  let box = null;
  if (!prefix) {
    for (let p = el.parentElement; p && p !== document.body; p = p.parentElement) {
      if (p.querySelectorAll(HEADS).length > 1) break;
      box = p;
    }
    if (!box || !box.querySelector(HEADS)) return 0;
  }
  const mine = () => prefix ? [...document.querySelectorAll("[name]")].filter((e) => e.name.startsWith(prefix + "["))
    : [...box.querySelectorAll("input,select,textarea")].filter((e) => e.tagName === el.tagName && (e.type || "") === (el.type || ""));
  const count = () => prefix ? new Set(mine().map((e) => (e.name.slice(prefix.length).match(/^\[(\d+)\]/) || [])[1])).size : mine().length;
  const btns = (box) => [...box.querySelectorAll("button, a, [role=button], input[type=button]")].filter((b) => isAdd(b) && visible(b) && !b.disabled);
  // 지금 마지막 줄에서 위로 올라가며 가장 가까운 추가 버튼. 줄마다 「+」가 있고 마지막 줄 것만 보이는 화면이 많아서 누를 때마다 다시 찾는다
  const addBtn = () => {
    const rows = mine().filter((e) => e.type !== "hidden");
    let b = (rows[rows.length - 1] || el).parentElement;
    while (b && b !== document.body) {
      const bs = btns(b);
      if (bs.length) return bs[bs.length - 1];
      if (b.querySelectorAll(HEADS).length > 1 || b === box) return null;
      b = b.parentElement;
    }
    return null;
  };
  let added = 0;
  for (let i = 0; i < n; i++) {
    const b = addBtn();
    if (!b) break;
    const before = count();
    b.click();
    if (!(await until(() => count() > before, 2000))) break;
    added++;
    await sleep(150);
  }
  return added;
};

// ---------------------------------------------------------------- 화면 지도용 개요
// 「이 화면 읽기」 뒤 패널이 앱에 보낸다. 앱이 AI 에 한 번 보여 주고 「이 덩어리는 장부의 자격증·수상, 줄은 구분을 고르고 채운 뒤
// 이 단추로 쌓는다, 이 칸은 취득일」 같은 지도를 받는다. 값은 넣지 않는다: 칸은 이름표·안내 글·보기 글·종류만, 단추는 글만,
// 글은 화면에 보이는 짧은 글(이메일·긴 숫자는 가림, 내 값은 앱이 한 번 더 가림). 덩어리는 칸·단추·글을 둘 이상 품는 가장 작은 조상이다
const ROW_BTN_RE = /^\s*(?:[+＋]\s*)?(?:[가-힣A-Za-z]{1,8}\s*)?(?:추가|등록|저장)(?:하기)?\s*$|^\s*[+＋]\s*$/;
const NEVER_BTN_RE = /제출|지원\s*하기|다음|임시|최종|완료|확인|취소|삭제|이전|로그|submit|next|save\s*draft/i;
S.outline = () => {
  const T = (x) => (x || "").replace(/\s+/g, " ").trim();
  const marks = S.marks || new Set();
  const live = (e) => e.hasAttribute && e.hasAttribute("data-sjh") && (!marks.size || marks.has(e.getAttribute("data-sjh")));
  function* ancestors(e) { for (let a = e; a && a !== document.documentElement; a = a.parentElement) yield a; }
  const items = [];
  let nbtn = 0;
  const skip = (e) => e.closest("script,style,noscript,template,option,[data-sjh-layer],svg") || !visible(e);
  const walk = document.createTreeWalker(document.body, NodeFilter.SHOW_ELEMENT | NodeFilter.SHOW_TEXT, {
    acceptNode(n) {
      if (n.nodeType === 3) return n.parentElement && !skip(n.parentElement) && T(n.nodeValue) ? NodeFilter.FILTER_ACCEPT : NodeFilter.FILTER_SKIP;
      if (/^(SCRIPT|STYLE|NOSCRIPT|TEMPLATE|SVG|SELECT|OPTION)$/i.test(n.tagName) && !n.hasAttribute("data-sjh")) return NodeFilter.FILTER_REJECT;
      if (n.hasAttribute("data-sjh-layer")) return NodeFilter.FILTER_REJECT;
      return NodeFilter.FILTER_ACCEPT;
    } });
  for (let n = walk.nextNode(); n; n = walk.nextNode()) {
    if (n.nodeType === 3) {
      const t = MASK(T(n.nodeValue));
      if (t.length <= 120 && !(n.parentElement.closest("[data-sjh],button,[role=button]"))) items.push({ el: n.parentElement, t: "x", text: t });
      continue;
    }
    // 이번에 읽은 칸 표시만(옛 표시는 칸이 아니다). 칸 안의 칸(펼침 목록 단추 안 글칸 …)은 바깥 것 하나로
    if (n.hasAttribute("data-sjh") && live(n) && !(n.parentElement && [...ancestors(n.parentElement)].some(live))) {
      const s = n.getAttribute("data-sjh");
      if (!items.some((i) => i.sjh === s)) items.push({ el: n, t: "f", sjh: s });
      continue;
    }
    if (n.matches("button,[role=button],input[type=button],input[type=submit],a[class*=btn],a[class*=Btn]") && visible(n) && !n.closest("[data-sjh]")) {
      const t = MASK(btnText(n)).slice(0, 30);
      if (!t) continue;
      if (!n.hasAttribute("data-sjh-btn")) n.setAttribute("data-sjh-btn", "b" + Math.random().toString(36).slice(2, 7) + (nbtn++));
      items.push({ el: n, t: "b", id: n.getAttribute("data-sjh-btn"), text: t, off: !!n.disabled || n.getAttribute("aria-disabled") === "true" });
    }
  }
  // 조상마다 품은 것 수. 덩어리 = 둘 이상 품는 가장 가까운 조상, 그 부모 덩어리 = 더 많이 품는 가장 가까운 조상
  const count = new Map();
  for (const it of items) for (let a = it.el.parentElement; a && a !== document.documentElement; a = a.parentElement) count.set(a, (count.get(a) || 0) + 1);
  const ids = new Map(), boxes = [];
  const idOf = (a) => {
    if (ids.has(a)) return ids.get(a);
    const id = "g" + ids.size;
    ids.set(a, id);
    let p = a.parentElement;
    while (p && p !== document.documentElement && (count.get(p) || 0) <= (count.get(a) || 0)) p = p.parentElement;
    boxes.push({ id, parent: p && p !== document.documentElement ? idOf(p) : null });
    return id;
  };
  const out = [];
  for (const it of items) {
    let a = it.el.parentElement;
    while (a && a !== document.documentElement && (count.get(a) || 0) < 2) a = a.parentElement;
    const { el, ...rest } = it;
    out.push({ ...rest, box: a && a !== document.documentElement ? idOf(a) : null });
  }
  return { url: location.origin + location.pathname, boxes, items: out.slice(0, 1500) };
};
// 지도가 말한 덩어리: 그 덩어리 안 칸·단추 하나(표시)에서 위로, 지도의 단추와 구분 칸을 둘 다 품는 가장 작은 조상
const byMark = (m) => deep(`[data-sjh="${m}"],[data-sjh-btn="${m}"]`)[0] || null;
const boxOfMark = (m) => {
  const lb = deep(`[data-sjh-linebox="${m}"]`)[0];
  if (lb) return lb;
  const [a, b] = String(m).split("|").map(byMark);
  if (!a) return null;
  if (!b) return a.parentElement;
  let p = a.parentElement;
  while (p && !p.contains(b)) p = p.parentElement;
  return p;
};
// 줄 쌓기 단추 누르기(지도가 그 덩어리 안 단추로 짚은 것만). 「추가·등록·입력사항 저장」 꼴이 아니거나 제출·다음·임시 저장 꼴이면 안 누른다.
// 누른 뒤 덩어리가 바뀌기(칸이 늘거나, 적은 칸이 비거나 사라짐)를 기다린다
S.pressRow = async (btnId, boxMark) => {
  const b = byMark(btnId);
  if (!b || !visible(b)) return "none";
  const t = btnText(b);
  if (!ROW_BTN_RE.test(t) || NEVER_BTN_RE.test(t)) return "refused";
  const box = boxMark ? boxOfMark(boxMark) : b.parentElement;
  const sig = () => box ? [...box.querySelectorAll("input,textarea,select," + TRIG)].map((e) => (e.value || "") + (isCombo(e) ? comboText(e) : "")).join("|") + box.querySelectorAll("input,textarea,select").length : "";
  if (b.disabled || b.getAttribute("aria-disabled") === "true") await until(() => !b.disabled && b.getAttribute("aria-disabled") !== "true", 1500);
  if (b.disabled || b.getAttribute("aria-disabled") === "true") return "disabled";
  const before = sig();
  press(b);
  const ok = await until(() => sig() !== before, 2500);
  await sleep(200);
  return ok ? "ok" : "stuck";
};
// 줄 적기 덩어리: 지도가 짚은 구분 칸과 저장 단추를 둘 다 품는 가장 작은 조상에 표시를 붙인다(다시 읽어도 칸 표시가 바뀌어도 그대로)
S.lineBox = (gate, btnId, gated = true) => {
  const box = boxOfMark(gate + "|" + btnId), g = els(gate)[0];
  if (!box || !g) return null;
  if (!box.hasAttribute("data-sjh-linebox")) box.setAttribute("data-sjh-linebox", "L" + Math.random().toString(36).slice(2, 8));
  if (gated) g.setAttribute("data-sjh-gate", "1");   // 구분 없이 「채우고 저장」만 되풀이하는 덩어리는 칸을 하나 짚기만 한다
  return box.getAttribute("data-sjh-linebox");
};
// 지도의 「+」(줄 늘리기) 단추를 n 번 누른다. 누를 때마다 칸이 늘었는지 본다(안 늘면 멈춤). 글 모양이 줄 늘리기 꼴일 때만
S.rowBtn = async (btnId, n) => {
  let added = 0;
  for (let i = 0; i < Math.min(n, 10); i++) {
    const b = byMark(btnId);
    if (!b || !visible(b) || !ROW_BTN_RE.test(btnText(b)) || NEVER_BTN_RE.test(btnText(b))) break;
    const count = () => deep("input,select,textarea," + TRIG).length;
    const before = count();
    press(b);
    if (!(await until(() => count() > before, 2000))) break;
    added++;
    await sleep(150);
  }
  return added;
};
// 줄 적기 덩어리의 「구분」 고르기: 보기 중 장부 묶음 이름(자격증·수상 …)이 든 것. 이미 고른 값이 그 묶음이면 그대로
S.gate = async (boxMark, words) => {
  const box = boxOfMark(boxMark), g = box && box.querySelector("[data-sjh-gate]");
  const sjh = g && g.getAttribute("data-sjh");
  const el = g;
  if (!el || !sjh) return "none";
  const n = (x) => (x || "").replace(/[\s\-.()·,\/]/g, "").toLowerCase();
  if (isCombo(el) && !comboEmpty(el) && words.some((w) => n(comboText(el)).includes(n(w)) || n(w).includes(n(comboText(el))))) return "ok";
  words = [...new Set(words.filter(Boolean))];
  const many = () => {   // 묶음 이름이 든 보기가 여럿(대학교(2,3년)·대학교(4년)): 고르지 않고 그 보기들을 돌려준다(앱이 그 줄에 맞는 하나를 정함)
    let seen = [];
    try { seen = el.tagName === "SELECT" ? [...el.options].slice(1).map((o) => o.text.trim()) : JSON.parse(el.getAttribute("data-sjh-opts") || "[]"); } catch (e) {}
    const hit = seen.filter((o) => words.some((w) => n(w) && (n(o).includes(n(w)) || n(w).includes(n(o)))));
    return hit.length > 1 && !hit.some((o) => words.some((w) => n(o) === n(w))) ? { many: hit } : null;
  };
  for (const w of words) {
    if (el.tagName === "SELECT") {
      const o = [...el.options].find((o) => o.index > 0 && (n(o.text).includes(n(w)) || n(w).includes(n(o.text)) && n(o.text)));
      if (o) { el.focus(); el.value = o.value; el.dispatchEvent(new Event("input", { bubbles: true })); el.dispatchEvent(new Event("change", { bubbles: true })); return "ok"; }
      continue;
    }
    const r = await S.combo(sjh, w);
    if (r === "ok") return "ok";
    if (r === "nopopup") return r;
    const m = many();   // 펼쳐 본 보기로 이미 알 수 있으면 다시 펼치지 않는다
    if (m) return m;
  }
  return many() || "nomatch";
};
// 장부 줄 e 가 이 덩어리에 이미 쌓였나: 이름이 보이거나, 이름이 달라도(장부 SQLD ↔ 화면 SQL 개발자) 기관과 연월이 가까이 같이 보이면
S.listed = (mark, e) => {
  const n = (x) => (x || "").replace(/[\s\-.()·,\/년월]/g, "").toLowerCase();
  const t = n(S.boxText(mark));
  if (e.name && n(e.name).length >= 2 && t.includes(n(e.name))) return true;
  const org = n(e.org), ym = e.ym || "";
  if (org.length < 2 || ym.length !== 6) return false;
  for (let i = t.indexOf(ym); i >= 0; i = t.indexOf(ym, i + 1))
    if (t.slice(Math.max(0, i - 80), i + 80).includes(org)) return true;
  return false;
};
// 덩어리 글(이미 쌓인 줄을 알아보는 데 씀, 이 PC 앱에만 보냄)
// 덩어리 글: 줄 적기 덩어리에서 위로, 다른 칸(그 덩어리 밖 data-sjh)이 들지 않는 가장 큰 조상까지(쌓인 줄 목록은 칸 옆에 따로 있다)
S.boxText = (mark) => {
  let b = boxOfMark(mark);
  if (!b) return "";
  const box = b;
  while (b.parentElement && b.parentElement !== document.body
    && ![...b.parentElement.querySelectorAll("[data-sjh]")].some((e) => !box.contains(e))) b = b.parentElement;
  return (b.innerText || "").slice(0, 4000);
};

// 「이 화면 구조 보내기」: 채우기가 잘 안 되는 화면을 연습 지원서로 만들 수 있게 화면 뼈대만 HTML 로 돌려준다.
// 칸 값·숨은 값·주소 뒤 물음표 부분·이미지·스크립트는 빼고, 글 속 이메일·긴 숫자는 가린다(이름 같은 내 값은 앱이 한 번 더 가림)
const MASK = (t) => t.replace(/[\w.+-]+@[\w-]+(\.[\w-]+)+/g, "＊@＊").replace(/\d[\d\s-]{5,}\d/g, (m) => m.replace(/\d/g, "0"));
const cleanTree = (root) => {
  root.querySelectorAll("[data-sjh-layer]").forEach((e) => e.remove());
  root.querySelectorAll("script,noscript,template:not([shadowrootmode]),object,embed,canvas,video,audio").forEach((e) => e.remove());
  root.querySelectorAll("svg").forEach((e) => { e.innerHTML = ""; });
  for (const e of root.querySelectorAll("*")) {
    for (const a of [...e.attributes]) {
      const n = a.name.toLowerCase();
      if (n === "value" || n === "checked" || n === "selected" || n === "srcdoc" || n === "srcset" || n.startsWith("data-sjh")) e.removeAttribute(a.name);
      else if (n === "src" || n === "href" || n === "action") e.setAttribute(a.name, (a.value || "").split(/[?#]/)[0].slice(0, 200));
      else if (n === "style" && /url\(/i.test(a.value)) e.setAttribute(a.name, a.value.replace(/url\([^)]*\)/gi, "none"));
      else if (a.value) e.setAttribute(a.name, MASK(a.value).slice(0, 500));
    }
    if (e.tagName === "TEXTAREA") e.textContent = "";
  }
  const w = document.createTreeWalker(root, NodeFilter.SHOW_TEXT | NodeFilter.SHOW_COMMENT);
  const drop = [];
  for (let n = w.nextNode(); n; n = w.nextNode()) {
    if (n.nodeType === 8) drop.push(n); else n.nodeValue = MASK(n.nodeValue);
  }
  drop.forEach((n) => n.remove());
};
S.skeleton = () => {
  const orig = [...document.documentElement.querySelectorAll("*")];
  const root = document.documentElement.cloneNode(true);
  const copy = [...root.querySelectorAll("*")];
  // 열린 shadow DOM 은 복사본에 안 따라온다: <template shadowrootmode="open"> 으로 붙인다
  orig.forEach((e, i) => {
    if (!e.shadowRoot || !copy[i]) return;
    const t = document.createElement("template");
    t.setAttribute("shadowrootmode", "open");
    const box = document.createElement("div");
    box.innerHTML = e.shadowRoot.innerHTML;
    cleanTree(box);
    t.innerHTML = box.innerHTML;
    copy[i].prepend(t);
  });
  cleanTree(root);
  const html = "<!doctype html>\n" + root.outerHTML;
  return { url: location.origin + location.pathname, title: MASK(document.title || ""), top: window === window.top,
           html: html.length > 3000000 ? html.slice(0, 3000000) : html };
};

S.text = () => [document.title || "", document.body ? document.body.innerText : ""];

// 칸이 새로 생기거나 꺼진 칸이 켜지면(학력 구분을 고르면 학교 칸이 켜지는 화면) 패널에 알려 다시 읽게 한다.
// 앱이 채우는 동안 생긴 변화는 패널이 무시한다. 잦은 변화는 1초 모아서 한 번만.
let domTimer = 0;
const domObs = new MutationObserver((ms) => {
  const hit = ms.some((m) => (m.type === "attributes" && m.attributeName === "disabled" && !m.target.disabled
      && /^(INPUT|SELECT|TEXTAREA)$/.test(m.target.tagName))
    || [...m.addedNodes].some((n) => n.nodeType === 1 && !n.hasAttribute("data-sjh-layer")
      && (n.matches("input, select, textarea") || n.querySelector("input:not([type=hidden]), select, textarea"))));
  if (!hit) return;
  clearTimeout(domTimer);
  domTimer = setTimeout(() => send({ type: "sjh-dom" }), 1000);
});
if (document.body) domObs.observe(document.body, { subtree: true, childList: true, attributes: true, attributeFilter: ["disabled"] });
})();
