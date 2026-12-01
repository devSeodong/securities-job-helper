// 툴바 아이콘을 누르면 옆 패널이 열린다. 패널은 지금 보는 탭을 따라간다.
chrome.sidePanel.setPanelBehavior({ openPanelOnActionClick: true }).catch(() => {});

// 패널을 닫거나 다른 탭으로 옮기면, 그 탭에 그려 둔 테두리·말풍선을 지운다(패널이 닫히면 패널 쪽 코드는 더 못 돈다).
const clearTab = (tabId) => {
  if (typeof tabId !== "number") return;
  chrome.scripting.executeScript({
    target: { tabId, allFrames: true },
    func: () => { try { if (window.__sjh && window.__sjh.clear) window.__sjh.clear(); } catch (e) {} },
  }).catch(() => {});
};
chrome.runtime.onConnect.addListener((port) => {
  if (port.name !== "sjh-panel") return;
  let tabId = null;
  port.onMessage.addListener((m) => {
    if (!m || typeof m.tabId !== "number") return;
    if (tabId !== null && tabId !== m.tabId) clearTab(tabId);
    tabId = m.tabId;
  });
  port.onDisconnect.addListener(() => clearTab(tabId));
});
