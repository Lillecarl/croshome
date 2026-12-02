// The colours every style here reads, one sheet per document, from the desk's
// theme. Until the background script has one, no style shows: their colours
// come from nowhere else. A global, not a const: this file runs again for
// each content script entry that names it.
globalThis.catppuccinPalette ??= (() => {
  const sheet = new CSSStyleSheet();
  const derived = {};
  const changed = new Set();
  let theme;
  const render = () => {
    if (theme !== undefined) {
      sheet.replaceSync(globalThis.ctpPalette.rules(theme.palette, derived));
    }
    for (const each of changed) {
      each();
    }
  };
  const set = (next) => {
    theme = next;
    render();
  };
  chrome.storage.local.get("theme").then(({ theme }) => set(theme));
  chrome.storage.onChanged.addListener((changes) => {
    if (changes.theme !== undefined) {
      set(changes.theme.newValue);
    }
  });
  // A style adds the colours it derives and reads the channels of.
  const add = (more) => {
    Object.assign(derived, more);
    render();
  };
  return { sheet, add, ready: () => theme !== undefined, onChange: (each) => changed.add(each) };
})();

// Runs before each style's own file, which calls `catppuccin` with its
// sections: a page has one if any of its rules matches, as @-moz-document.
globalThis.catppuccin = (name, sections, derived) => {
  const done = (globalThis.catppuccinDone ??= new Set());
  // A style whose rules need two content scripts may run twice.
  if (done.has(name)) {
    return;
  }
  done.add(name);

  const { href, hostname } = location;
  const matches = ([kind, value]) => {
    switch (kind) {
      case "domain":
        return hostname === value || hostname.endsWith(`.${value}`);
      case "url-prefix":
        return href.startsWith(value);
      case "url":
        return href === value;
      default:
        return new RegExp(`^(?:${value})$`).test(href);
    }
  };
  const css = sections
    .filter(({ rules }) => rules.some(matches))
    .map((section) => section.css)
    .join("\n");
  if (css === "") {
    return;
  }

  const sheet = new CSSStyleSheet();
  sheet.replaceSync(css);
  const palette = globalThis.catppuccinPalette;
  let on = true;
  const wanted = () => on && palette.ready();
  // After the page's own sheets, so equal selectors win. A page that replaces
  // its adopted sheets drops this one.
  const show = () => {
    const others = [...document.adoptedStyleSheets].filter((each) => each !== sheet && each !== palette.sheet);
    document.adoptedStyleSheets = wanted() ? [...others, palette.sheet, sheet] : others;
  };
  const keep = () => {
    if (wanted() !== [...document.adoptedStyleSheets].includes(sheet)) {
      show();
    }
  };
  palette.onChange(keep);
  palette.add(derived);
  document.addEventListener("DOMContentLoaded", keep);
  addEventListener("load", keep);

  const set = ({ off = [] }) => {
    on = !off.includes(hostname);
    keep();
    // The background script marks this tab's button from it.
    chrome.runtime.sendMessage({ styled: on }).catch(() => undefined);
  };
  chrome.storage.local.get("off").then(set);
  chrome.storage.onChanged.addListener((changes) => {
    if (changes.off !== undefined) {
      set({ off: changes.off.newValue });
    }
  });
};
