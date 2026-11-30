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

// A page that a style matches says whether that style is on there. Chrome
// drops a tab's own icon and title when it navigates, so a page with no style
// shows the manifest's default.
chrome.runtime.onMessage.addListener(({ styled }, { tab, frameId }) => {
  if (tab?.id === undefined || frameId !== 0 || typeof styled !== "boolean") {
    return;
  }
  const tabId = tab.id;
  const state = styled ? "on" : "off";
  void chrome.action.setIcon({ tabId, path: { 16: `icons/${state}-16.png`, 32: `icons/${state}-32.png` } });
  void chrome.action.setTitle({
    tabId,
    title: styled ? "Catppuccin is on here: click to turn it off" : "Catppuccin is off here: click to turn it on",
  });
});
