importScripts("palette.js");

// The button's icon, as build.py draws its grey files: a filled dot when the
// styles are on, a ring when off, a thin ring in the muted colour when no
// style matches. In the theme's accent.
const ICON_SIZES = [16, 32];
const icons = (state, palette) =>
  Object.fromEntries(
    ICON_SIZES.map((size) => {
      const canvas = new OffscreenCanvas(size, size);
      const context = canvas.getContext("2d");
      const line = size / 8;
      const outer = size / 2 - line / 2;
      context.fillStyle = context.strokeStyle = state === "none" ? palette.overlay0 : palette.accent;
      context.beginPath();
      if (state === "on") {
        context.arc(size / 2, size / 2, outer, 0, 2 * Math.PI);
        context.fill();
      } else {
        context.lineWidth = state === "off" ? line : line / 2;
        context.arc(size / 2, size / 2, outer - context.lineWidth / 2, 0, 2 * Math.PI);
        context.stroke();
      }
      return [size, context.getImageData(0, 0, size, size)];
    }),
  );

// The desk's theme, from the native host, which sends the shell's theme.json
// when it connects and again each time it changes. An open port keeps this
// worker running.
const HOST = "org.domicile.theme";
const RETRY_MS = 5000;
const connect = () => {
  const port = chrome.runtime.connectNative(HOST);
  port.onMessage.addListener(({ slug, variant, properties }) => {
    try {
      const palette = globalThis.ctpPalette.fromTheme(properties, variant);
      void chrome.storage.local.set({ theme: { slug, variant, palette } });
      void chrome.action.setIcon({ imageData: icons("none", palette) });
    } catch (error) {
      console.error(`${HOST}: ${slug}:`, error);
    }
  });
  port.onDisconnect.addListener(() => {
    console.warn(`${HOST} disconnected:`, chrome.runtime.lastError?.message);
    setTimeout(connect, RETRY_MS);
  });
};
connect();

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
  void chrome.storage.local.get("theme").then(({ theme }) =>
    chrome.action.setIcon(
      theme === undefined
        ? { tabId, path: { 16: `icons/${state}-16.png`, 32: `icons/${state}-32.png` } }
        : { tabId, imageData: icons(state, theme.palette) },
    ),
  );
  void chrome.action.setTitle({
    tabId,
    title: styled ? "Site Themes is on here: click to turn it off" : "Site Themes is off here: click to turn it on",
  });
});
