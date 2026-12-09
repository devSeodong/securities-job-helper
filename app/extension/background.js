// 툴바 아이콘을 누르면 옆 패널이 열린다. 패널은 지금 보는 탭을 따라간다.
chrome.sidePanel.setPanelBehavior({ openPanelOnActionClick: true }).catch(() => {});

// 패널을 닫거나 다른 탭으로 옮기면, 그 탭에 그려 둔 테두리·말풍선을 지운다(패널이 닫히면 패널 쪽 코드는 더 못 돈다).
// 백그라운드(서비스 워커)는 30초쯤 할 일이 없으면 잠들고, 잠들면 기억(변수)과 패널과의 연결이 함께 사라진다.
// 그래서 ① 패널이 보는 탭을 storage.session 에 적어 두고 ② 패널이 닫히면 Chrome 이 깨워 주는 sidePanel.onClosed 로 지우고
// ③ 연결이 끊길 때(패널 닫힘)도 지운다. 지우기는 content.js 가 없어도(확장을 다시 불러온 뒤) 화면에 남은 표시만 보고 한다
const CLEAR = () => {
  const deep = (sel, root = document) => {
    const out = [...root.querySelectorAll(sel)];
    const walk = (r) => { for (const e of r.querySelectorAll("*")) if (e.shadowRoot) { out.push(...e.shadowRoot.querySelectorAll(sel)); walk(e.shadowRoot); } };
    walk(root);
    return out;
  };
  try { if (window.__sjh && window.__sjh.clear) window.__sjh.clear(); } catch (e) {}
  for (const el of deep("[data-sjh-mark]")) {
    try { const [o, off] = JSON.parse(el.getAttribute("data-sjh-mark")); el.style.outline = o; el.style.outlineOffset = off; } catch (e) { el.style.outline = ""; }
    el.removeAttribute("data-sjh-mark");
  }
  for (const l of deep("[data-sjh-layer]")) l.remove();
  return true;
};
const clearTab = (tabId) => {
  if (typeof tabId !== "number") return Promise.resolve();
  return chrome.scripting.executeScript({ target: { tabId, allFrames: true }, func: CLEAR }).catch(() => {});
};
const KEY = "panelTabs";   // 창 번호 → 패널이 보고 있는 탭(잠들었다 깨도 남는다)
const tabs = async () => ((await chrome.storage.session.get(KEY))[KEY] || {});
const setTab = async (windowId, tabId) => {
  const t = await tabs();
  if (tabId == null) delete t[windowId]; else t[windowId] = tabId;
  await chrome.storage.session.set({ [KEY]: t });
};
const closeWindow = async (windowId) => {
  const t = await tabs();
  const ids = windowId == null ? Object.values(t) : [t[windowId]];
  for (const id of ids) await clearTab(id);
  if (windowId == null) await chrome.storage.session.set({ [KEY]: {} }); else await setTab(windowId, null);
};

chrome.runtime.onConnect.addListener((port) => {
  if (port.name !== "sjh-panel") return;
  let me = null;   // { windowId, tabId }
  port.onMessage.addListener(async (m) => {
    if (!m || typeof m.tabId !== "number") return;   // { ping } 만 온 것은 깨어 있게 하는 신호
    const before = (await tabs())[m.windowId];
    if (typeof before === "number" && before !== m.tabId) await clearTab(before);
    me = { windowId: m.windowId, tabId: m.tabId };
    await setTab(m.windowId, m.tabId);
  });
  // 패널이 닫힘(또는 다시 불러옴). 잠들어서 끊긴 것이면 패널이 곧 다시 붙어 탭을 알려 준다
  port.onDisconnect.addListener(() => { if (me) closeWindow(me.windowId); });
});

// Chrome 이 패널 닫힘을 알려 준다(잠든 백그라운드도 깨움)
if (chrome.sidePanel.onClosed) chrome.sidePanel.onClosed.addListener((info) => closeWindow(info && info.windowId));
