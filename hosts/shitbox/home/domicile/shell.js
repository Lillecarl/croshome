// Bootstrap domicile shell: windows side by side, kitty on Meta+Return.
// Stands in until the Svelte shell can.

// The SDK's InhibitorAction.Toggle; this file imports nothing.
const TOGGLE = 2;

export const Shell = (root, domicile) => {
  const main = document.createElement("main");
  main.style.cssText =
    "display: flex; gap: 8px; height: 100vh; padding: 8px; box-sizing: border-box; background: #1e1e2e";
  root.append(main);
  const shown = new Map();

  const draw = () => {
    // Menus and tooltips have a parent; they are not tiled.
    const windows = (domicile.windows.list ?? []).filter(
      (window) => window.parent === undefined,
    );
    for (const [appId, app] of shown) {
      if (!windows.some((window) => window.appId === appId)) {
        app.remove();
        shown.delete(appId);
      }
    }
    for (const { appId } of windows) {
      let app = shown.get(appId);
      if (app === undefined) {
        app = document.createElement("app");
        app.setAttribute("app-id", appId);
        app.style.cssText = "border-radius: 8px; flex: 1";
        main.append(app);
        shown.set(appId, app);
      }
      app.style.outline =
        appId === domicile.windows.focused ? "2px solid #74c7ec" : "none";
    }
  };

  draw();
  domicile.windows.on("change", draw);
  domicile.windows.on("focuschange", draw);

  const terminal = () => domicile.processes.launch(["kitty"]);
  // ../domicile.nix installs it.
  const quit = () => domicile.processes.launch(["domicile-quit"]);
  domicile.keyboard.grab("Meta+Return");
  domicile.keyboard.grab("Meta+Shift+E");
  // Reaches the shell even in a VM viewer that holds the desktop's shortcuts,
  // and toggles that hold.
  domicile.keyboard.grab("Meta+Escape", { whileInhibited: true });
  domicile.keyboard.on("shortcut", ({ chord }) => {
    switch (chord) {
      case "Meta+Return":
        terminal();
        break;
      case "Meta+Shift+E":
        quit();
        break;
      case "Meta+Escape":
        domicile.keyboard.switchShortcutsInhibitor(TOGGLE);
        break;
    }
  });
};
