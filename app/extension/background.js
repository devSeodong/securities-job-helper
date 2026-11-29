// 툴바 아이콘을 누르면 옆 패널이 열린다. 패널은 지금 보는 탭을 따라간다.
chrome.sidePanel.setPanelBehavior({ openPanelOnActionClick: true }).catch(() => {});
