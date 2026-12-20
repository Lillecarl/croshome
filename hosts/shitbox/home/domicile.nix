# The user's half of the domicile desktop. greetd's domicile login screen
# starts it (../domicile.nix).
{
  config,
  lib,
  pkgs,
  ...
}:
let
  extensions = import ./domicile/extensions.nix { inherit pkgs; } // {
    site-themes = pkgs.callPackage ./domicile/site-themes { };
  };
  # Loaded from writable copies, not the store: Chromium writes an unpacked
  # extension's indexed declarativeNetRequest rules into its own directory,
  # and Ghostery's ads list failed to load from the read-only store path
  # ("dnr-ads.json: Internal error while parsing rules").
  extensionDir = "${config.xdg.dataHome}/domicile/extensions";

  terminalApp = pkgs.runCommand "domicile-terminal" { } ''
    install -Dm644 ${../../fp4/apps/terminal.js} $out/terminal.js
  '';

  # The desk's colours follow the catppuccin module, as the rest of the system
  # does: the shell wears the flavour's tinted-theming scheme, and domicile's
  # accent, which GTK and the shell read, is the module's accent.
  inherit (config.catppuccin) flavor accent;
  palette = lib.importJSON "${config.catppuccin.sources.palette}/palette.json";

  # Sends the shell's theme to the site-themes extension, which paints sites
  # in it. The engine finds a host by a manifest in its profile directory.
  themeHost = pkgs.writers.writePython3Bin "domicile-theme-host" {
    libraries = ps: [
      ps.anyio
      ps.watchfiles
    ];
    flakeIgnore = [ "E501" ];
  } (builtins.readFile ./domicile/site-themes/theme-host.py);

  # The id comes from the `key` in its manifest, so it is the Web Store's.
  bitwardenPage = "chrome-extension://nngceckbapebfimnlniiiahkandclblb/popup/index.html?uilocation=popout";

  # Sites as apps: a window of their own with no address bar, in a browser
  # profile, raised rather than opened again (docs/architecture/WEB-APPS.md
  # in domicile). Icons are Papirus names.
  webApps = {
    slack-work = {
      name = "Slack (Work)";
      url = "https://dynamist.slack.com/";
      profile = "work";
      icon = "slack";
    };
    gmail-work = {
      name = "Gmail (Work)";
      url = "https://mail.google.com/";
      profile = "work";
      icon = "gmail";
    };
    calendar-work = {
      name = "Google Calendar (Work)";
      url = "https://calendar.google.com/";
      profile = "work";
      icon = "calendar";
    };
    messenger = {
      name = "Messenger";
      url = "https://www.messenger.com/";
      profile = "personal";
      icon = "caprine";
    };
    element = {
      name = "Element (Matrix)";
      url = "https://app.element.io/";
      profile = "personal";
      icon = "element";
    };
    # The extension's own page, so its unlocked vault. Each profile has one.
    bitwarden = {
      name = "Bitwarden (Personal)";
      url = bitwardenPage;
      profile = "personal";
      icon = "bitwarden";
    };
    bitwarden-work = {
      name = "Bitwarden (Work)";
      url = bitwardenPage;
      profile = "work";
      icon = "bitwarden";
    };
    migadu = {
      name = "Migadu Mail";
      url = "https://mail.migadu.com/";
      profile = "personal";
      icon = "mail-client";
    };
    gmail-personal = {
      name = "Gmail (Personal)";
      url = "https://mail.google.com/";
      profile = "personal";
      icon = "gmail";
    };
    discord = {
      name = "Discord";
      url = "https://discord.com/app";
      profile = "personal";
      icon = "discord";
    };
  };
in
{
  xdg.desktopEntries =
    lib.mapAttrs (id: app: {
      inherit (app) name icon;
      # Quoted: `?` is reserved in an Exec.
      exec = ''domicile open --app --profile ${app.profile} --id ${id} --reuse focus "${app.url}"'';
      categories = [ "Network" ];
    }) webApps
    // {
      # The phone's Terminal app module, from domicile-svelte's shared/terminal.
      # Domicile serves every file in a module's directory, so it gets one.
      domicile-terminal = {
        name = "Terminal";
        icon = "utilities-terminal";
        exec = "domicile open --app ${terminalApp}/terminal.js";
        categories = [
          "System"
          "TerminalEmulator"
        ];
      };
    };

  # A copy is replaced only when its store path changes, so the rules Chromium
  # indexed into it stay. A running desktop loads a replaced one on
  # `domicile load-extension <dir>`, or its next start. Before linkGeneration,
  # which links the config naming them: domicile reads it as soon as it
  # changes.
  home.activation.domicileExtensions = lib.hm.dag.entryBetween [ "linkGeneration" ] [ "writeBoundary" ] (
    lib.concatStrings (
      lib.mapAttrsToList (name: source: ''
        if [ "$(readlink ${extensionDir}/${name}.source)" != "${source}" ]; then
          run mkdir -p ${extensionDir}
          run rm -rf ${extensionDir}/${name}
          run cp -r --no-preserve=mode ${source} ${extensionDir}/${name}
          run ln -sfn ${source} ${extensionDir}/${name}.source
        fi
      '') extensions
    )
  );

  # The routing domicile installs system-wide, again where it outranks
  # ~/.config/xdg-desktop-portal/portals.conf. That file, from `kitten
  # desktop-ui enable-portal`, sends file choosers to kitty, which draws them
  # as a layer-shell panel: domicile has none, and the chooser times out.
  xdg.configFile."xdg-desktop-portal/domicile-portals.conf".text = ''
    [preferred]
    default=domicile
    org.freedesktop.impl.portal.Secret=gnome-keyring
  '';

  xdg.configFile."domicile/shell.js".source = ./domicile/shell.js;

  # The id is the extension's, from the `key` build.py pins.
  home.file.".local/state/domicile/profile/NativeMessagingHosts/org.domicile.theme.json".text =
    builtins.toJSON
      {
        name = "org.domicile.theme";
        description = "The domicile-svelte shell's theme";
        path = lib.getExe themeHost;
        type = "stdio";
        allowed_origins = [ "chrome-extension://febfalagllnkhkmacfgiinmcldnlgkne/" ];
      };

  # Without an icon theme domicile looks icons up in hicolor only, where
  # tray icons named from a full theme do not exist. catppuccin
  # installs Papirus (catppuccin-papirus-folders).
  xdg.configFile."domicile/domicile.json".text = builtins.toJSON {
    theme.icon_theme = "Papirus-Dark";
    theme.accent_color = palette.${flavor}.colors.${accent}.hex;
    input.keyboard.keymaps = import ../keymaps.nix;
    # The Huawei comes first, so it is primary. The BenQ stands right of it,
    # turned a quarter clockwise, so its content turns back: rotate-90.
    # Measured with a ruler page: the Huawei's 1440 px span about 1250 BenQ
    # px, from BenQ y ≈ 282 (250 read + 32 px bar). Scale 0.87 makes a logical
    # pixel the same physical size on both, so the pointer crosses level
    # along the whole edge; 282 / 0.87 ≈ 324 puts the BenQ that far above.
    output.profiles = [
      {
        name = "desk";
        displays = [
          {
            display = "HWV XWU-CBA";
            position = [
              0
              0
            ];
          }
          {
            display = "BNQ BenQ XL2430T Y9F00496SL0";
            position = [
              2560
              (-324)
            ];
            scale = 0.87;
            refresh = 144;
            transform = "rotate-90";
          }
        ];
      }
    ];
    # A playing video or another inhibitor holds both off.
    idle = {
      lock_after_seconds = 600;
      blank_after_seconds = 1800;
      # The mouse moves by itself.
      ignore_pointer_motion = true;
    };
    # Unpacked, not from the Web Store: see ./domicile/extensions.nix.
    extensions.unpacked = [
      "${extensionDir}/bitwarden"
      "${extensionDir}/site-themes"
      "${extensionDir}/ghostery"
      "${extensionDir}/privacy-pass"
      # Vim scrolling and link hints, from its checkout.
      "~/Code/domicile-svelte/extensions/pagekeys"
    ];
    # Each profile has its own sign-ins, site data and extensions. The default
    # is the profile browsing always used, so its sign-ins stay.
    browser = {
      profiles = {
        personal = {
          name = "Personal";
          color = "#0d9488";
        };
        work = {
          name = "Work";
          color = "#d97706";
        };
        private = {
          name = "Private";
          color = "#a78bfa";
          private = true;
        };
      };
      order = [
        "personal"
        "work"
        "private"
      ];
      default_profile = "personal";
      default_private_profile = "private";
      sites."dynamist.slack.com" = "work";
    };
    # Element desktop on the desktop's own browser rather than its bundled
    # Chromium, beside the element web app to compare. See ELECTRON-APPS.md
    # in domicile's docs/use.
    electron.apps = [ "element-desktop.desktop" ];
    # Read by the domicile-svelte shell (desktop/shell/src/options.ts). Suggestions
    # send each typed search to Kagi, the search engine already used.
    shell_options = {
      # A tinted-theming scheme. Its light or dark reaches pages and apps.
      # `domicile send-shell theme pick` tries others until the shell restarts.
      theme = "catppuccin-${flavor}";
      suggest = "https://kagi.com/api/autosuggest?q=%s";
      # The file browser (Meta+E) trashes, renames, copies and moves with it.
      gio = lib.getExe' pkgs.glib "gio";
      # The phone's wallpaper: Chromium's three blues around the NixOS snowflake.
      wallpaper = "${../../../assets/domicile/wallpaper.png}";
      wallpaperFit = "centred";
      # The wallpaper's animation draws every frame, under every animation.
      chase = false;
    };
  };

  # Element desktop lays this over its bundled config. The bundled
  # default_theme ("light") counts as a choice, so Element ignored "match
  # system theme"; app.element.io sets none.
  xdg.configFile."Element/config.json".text = builtins.toJSON { default_theme = null; };

  home.packages = [
    # domicile names itself in XDG_CURRENT_DESKTOP, which Chromium's safeStorage
    # does not know, so it falls back to a hardcoded key. gnome-keyring runs.
    (pkgs.element-desktop.override { commandLineArgs = "--password-store=gnome-libsecret"; })
    # SIGTERM ends domicile cleanly. Its control socket is
    # domicile-ipc.<launcher pid>.sock, and every app it starts has it.
    (pkgs.writeShellScriptBin "domicile-quit" ''
      pid=''${DOMICILE_SOCK##*/domicile-ipc.}
      pid=''${pid%.sock}
      case $pid in
        "" | *[!0-9]*) echo "domicile-quit: no domicile in DOMICILE_SOCK='$DOMICILE_SOCK'" >&2; exit 1 ;;
      esac
      exec kill -TERM "$pid"
    '')
  ];
}
