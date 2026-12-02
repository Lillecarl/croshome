// The colours every style here reads, one sheet per document. Until the
// background script has the desk's theme, Catppuccin's own: latte for a light
// page, mocha for a dark one, as the styles were compiled. A global, not a
// const: this file runs again for each content script entry that names it.
globalThis.catppuccinPalette ??= (() => {
  const sheet = new CSSStyleSheet();
  const derived = {};
  let theme;
  const render = () => {
    const { rules } = globalThis.ctpPalette;
    const { latte, mocha } = globalThis.ctpFlavors;
    sheet.replaceSync(
      theme === undefined
        ? `@media (prefers-color-scheme: light) { ${rules(latte, derived)} }
@media (prefers-color-scheme: dark) { ${rules(mocha, derived)} }`
        : rules(theme.palette, derived),
    );
  };
  const set = (next) => {
    theme = next;
    render();
  };
  render();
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
  return { sheet, add };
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
  globalThis.catppuccinPalette.add(derived);
  const palette = globalThis.catppuccinPalette.sheet;
  let on = true;
  // After the page's own sheets, so equal selectors win. A page that replaces
  // its adopted sheets drops this one.
  const show = () => {
    const others = [...document.adoptedStyleSheets].filter((each) => each !== sheet && each !== palette);
    document.adoptedStyleSheets = on ? [...others, palette, sheet] : others;
  };
  const keep = () => {
    if (on !== [...document.adoptedStyleSheets].includes(sheet)) {
      show();
    }
  };
  show();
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
