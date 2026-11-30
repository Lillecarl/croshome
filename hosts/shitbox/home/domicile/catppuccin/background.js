// A click on the button turns the styles off on the site, or on again.
chrome.action.onClicked.addListener(async ({ url }) => {
  if (url === undefined || !URL.canParse(url)) {
    return;
  }
  const { hostname } = new URL(url);
  const { off = [] } = await chrome.storage.local.get("off");
  await chrome.storage.local.set({
    off: off.includes(hostname) ? off.filter((each) => each !== hostname) : [...off, hostname],
  });
});

// A page some style matches says whether it is on there. Chrome clears a
// tab's badge when the tab navigates, so a page with no style keeps the
// manifest's default: no badge.
chrome.runtime.onMessage.addListener(({ styled }, { tab, frameId }) => {
  if (tab?.id === undefined || frameId !== 0 || typeof styled !== "boolean") {
    return;
  }
  const tabId = tab.id;
  void chrome.action.setBadgeText({ tabId, text: styled ? "on" : "off" });
  void chrome.action.setBadgeBackgroundColor({ tabId, color: styled ? "#cba6f7" : "#585b70" });
  void chrome.action.setTitle({
    tabId,
    title: styled ? "Catppuccin is on here: click to turn it off" : "Catppuccin is off here: click to turn it on",
  });
});
