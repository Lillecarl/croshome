# Domicile is the phone's desktop: greetd's login screen is a domicile desk
# with domicile-svelte's phone greeter, and the session runs its phone shell.
# domicile-svelte's `mobile` attribute builds every bundle
# (`pynix build --file . --attr mobile` there), and they are copied here:
# mobile/shell/dist/shell.js as ./domicile-shell.js,
# mobile/greeter/dist/greeter.js as ./domicile-greeter.js,
# mobile/apps/<name>/dist/<name>.js and shared/terminal/dist/terminal.js
# into ./apps/.
#
# Built natively on aarch64-linux (the fork's nix/native.nix), every
# derivation in the sandbox. ../dynhetz/chromium-pool.nix sends the engine, and only
# it, to the aws-arm-big-s3 pool; the engine keeps its build tree in S3
# between builds.
#
# Curried because Mobile NixOS passes no specialArgs; ../../default.nix calls it.
# `words` is built with the host's packages (../../default.nix fp4-words).
{ domicile, words }:
{ config, lib, pkgs, ... }:
let
  # The panel is 1080x2340 at about 410 dpi; Android draws it at 2.625. At
  # 2.5 the desk is 432x936, the size phone UIs are made for.
  # A touchscreen is no pointer input, so the pointer hides a second after
  # the desk starts and stays hidden until a mouse moves.
  desk.theme.cursor_hide_after_ms = 1000;
  # App icons for the launcher and Recents: Papirus has one for nearly
  # every app, where hicolor alone leaves most as a letter.
  desk.theme.icon_theme = "Papirus-Dark";
  # The login and the lock are a 4-digit PIN: a number pad, and the fourth
  # digit submits. The greeter and the phone shell read the same options.
  desk.shell_options = {
    pinPad = true;
    pinLength = 4;
    # The on-screen keyboard: Swedish letters (å, ä, ö), and how long a key
    # is held before it offers its other characters, such as é on e.
    keyboardLanguage = "swedish";
    keyboardLongPressMs = 300;
    # A circle under each finger, as Android's developer option.
    showTouches = true;
    # User is left-handed: the home bar's buttons and the shade's edit
    # button sit on the left.
    hand = "left";
    # The camera notch spans x 182..252 of the 432 px wide desk, measured
    # with a ruler on the screen; the status bar keeps clear of it.
    notchWidth = 72;
    # Those lengths are CSS pixels at the profile's scale 2.5; the display
    # size slider changes the scale, and they follow it.
    insetsAtScale = 2.5;
    # The vibration sliders of each kind scale feedbackd's own theme; the
    # shell writes the result as the theme `domicile`, which
    # ./default.nix names in GSettings.
    feedbackTheme = "${config.programs.feedbackd.package}/share/feedbackd/themes/default.json";
    # Chromium's three blues around the NixOS snowflake.
    wallpaper = "${../../assets/domicile/wallpaper.png}";
    # The keyboard's word suggestions and next words, Swedish and English
    # (pkgs/next-words: OpenSubtitles 2018).
    wordLists = map (language: "${language.wordList}") [ words.sv words.en ];
    nextWordTables = map (language: "${language.nextWords}") [ words.sv words.en ];
    wordListLanguages = [ "sv" "en" ];
    # The phone's own apps have their permissions with no prompt. NFC
    # photographs an ID card's front for its CAN.
    allow = [
      "${originOf "camera"} camera microphone"
      "${originOf "nfc"} camera"
    ];
    # Logout, Reboot and Shutdown end the session from one stray tap in the
    # drawer; the power key's menu has them. Android's dialer and messages
    # have no modem inside Waydroid; the shell's own Phone and Messages do.
    # The shell's own Settings opens the desktop's from Developer options.
    omitApps = [
      "domicile-settings.desktop"
      "domicile-logout.desktop"
      "domicile-reboot.desktop"
      "domicile-shutdown.desktop"
      "waydroid.com.google.android.dialer.desktop"
      "waydroid.com.google.android.apps.messaging.desktop"
    ];
  };
  # The shell dims, darkens and locks an idle phone on its own settings
  # (domicile-svelte#56). These are the backstop for a shell that fails: blanking
  # alone never locks, so both are set.
  desk.idle.blank_after_seconds = 600;
  desk.idle.lock_after_seconds = 600;
  # Swedish, as the on-screen keyboard is. An app with no input method, such
  # as Android under Waydroid, gets each character as a key on this keymap.
  # Android decodes keys with its own layout: a saved choice in its
  # /data/system/input-manager-state.xml beats the name Waydroid passes on
  # (waydroid.keyboard_layout), so it is set to Swedish there once, with
  # Ctrl+Space in an Android window.
  desk.input.keyboard.keymaps = [
    {
      name = "Swedish";
      xkb_layout = "se";
    }
  ];
  desk.extensions.unpacked = map (dir: "~/${dir}") (lib.attrValues extensionDirs);
  desk.output.profiles = [
    {
      name = "phone";
      displays = [
        {
          display = "DSI-1";
          scale = 2.5;
        }
      ];
    }
  ];

  /**
    The origin of the app module named `name`: domicile names it after the
    SHA-256 of the app's root, here the link `domicile open --app --name`
    keeps in the state directory (docs/architecture/APP-MODULES.md#origin),
    so a rebuild keeps it. The desk's state home is the default one.
  */
  originOf =
    name:
    "domicile://app-"
    + builtins.substring 0 32 (
      builtins.hashString "sha256" "${config.users.users.lillecarl.home}/.local/state/domicile/app-roots/${name}"
    );

  # The desktop's Bitwarden and Ghostery, from their release zips (see
  # ../../home/linux/domicile/extensions.nix). Loaded from writable copies:
  # Chromium writes an unpacked extension's indexed rules into its directory.
  # A copy is named after its store path, so a new version is a new copy.
  extensions = {
    inherit (import ../../home/linux/domicile/extensions.nix { inherit pkgs; }) bitwarden ghostery;
  };
  extensionDirs = lib.mapAttrs (
    _: source: ".local/share/domicile/extensions/${builtins.baseNameOf source}"
  ) extensions;

  apps = {
    camera = app "camera" "Camera" "accessories-camera";
    phone = app "phone" "Phone" "org.gnome.Calls";
    messages = app "messages" "Messages" "sm.puri.Chatty";
    # Reads cards through plugd's reader (hosts/fp4/plugd.nix).
    nfc = app "nfc" "NFC" "domicile-nfc";
    # domicile-svelte's shared/terminal; shitbox opens the same file.
    terminal = app "terminal" "Terminal" "utilities-terminal";
  };

  /** An app module from ./apps/<name>.js, with a desktop entry that opens it. */
  app =
    name: label: icon:
    pkgs.runCommand "domicile-${name}" { } ''
      install -Dm644 ${./apps + "/${name}.js"} $out/share/domicile-${name}/${name}.js
      install -Dm644 /dev/stdin $out/share/applications/domicile-${name}.desktop <<EOF
      [Desktop Entry]
      Type=Application
      Name=${label}
      Icon=${icon}
      Exec=${lib.getExe' config.programs.domicile.package "domicile"} open --app --name ${name} $out/share/domicile-${name}/${name}.js
      EOF
    '';

  /**
    A site as its own app window, in the default browser profile: it shares
    that profile's cookies, so it uses the login the Browser already holds.
    `--reuse focus` brings an open window forward rather than opening another.
  */
  webApp =
    name: label: icon: url:
    pkgs.writeTextDir "share/applications/domicile-${name}.desktop" ''
      [Desktop Entry]
      Type=Application
      Name=${label}
      Icon=${icon}
      Exec=${lib.getExe' config.programs.domicile.package "domicile"} open --app --id ${name} --reuse focus ${url}
    '';

  # Spotify needs no worker and no keep-awake code. Measured on the FP4:
  # Chromium neither throttles nor discards a page that plays audio, and the
  # engine runs with the screens off. Playback went on behind another app and
  # for 2 minutes with the screen off. A restored session wakes the window
  # without playback, so it does not resume after a restart.
  spotify = webApp "spotify" "Spotify" "spotify" "https://open.spotify.com";
in
{
  imports = [
    domicile.nixosModules.default
    ../../modules/nixos/domicile-greeter.nix
    ../../modules/nixos/domicile-widevine.nix
  ];

  programs.domicile = {
    enable = true;
    package =
      (import "${domicile}/nix/native.nix" {
        system = "aarch64-linux";
        inherit (domicile) rev;
      }).domicile;
    miracast = false;
    # Domicile has no built-in phone entries: polkit alone decides what the
    # locked shell may call. The script is domicile-svelte's
    # mobile/shell/lock.rules, copied with the shell bundles from the same
    # revision: a rule and the shell that calls it ship together.
    # callAudio is off: it serves modem calls through callaudiod, and Tre
    # gives fp4 none (VoLTE only); on, the locked screen could unmute the
    # microphone with no call up.
    lockRules = {
      users = [ "lillecarl" ];
      phone = {
        calls = true;
        sensors = true;
        feedbackApps = [ "org.domicile.Phone" ];
      };
      script = builtins.readFile ./domicile-lock.rules;
    };
  };

  # The cameras give raw Bayer frames that only libcamera turns into
  # pictures; PipeWire serves them through libcamera, and Chromium reads
  # PipeWire cameras only with this feature. Without it getUserMedia opens
  # /dev/video* directly and gets nothing usable.
  # --use-mobile-user-agent: sites see "Mobile" and Sec-CH-UA-Mobile ?1,
  # and serve their phone pages.
  # OverlayScrollbar: every page, the shell's and the apps' too, scrolls
  # with a phone's thin bar that fades, not the desktop's bar and arrows.
  # mode/overlay: its default mode follows the OS, which here says classic.
  # Chromium reads only the last --enable-features, so all go in one.
  environment.sessionVariables.DOMICILE_ENGINE_ARGS = "--enable-features=WebRtcPipeWireCamera,OverlayScrollbar:mode/overlay --use-mobile-user-agent";
  # The engine reaches a PipeWire camera through the Camera portal; domicile
  # adds itself as the backend once the frontend is on.
  xdg.portal.enable = true;

  programs.domicile-widevine.enable = true;

  # Not tmpfiles' `C`: it left the extensions' nested directories empty.
  # `--update=none` copies only what is missing, so a login after the first
  # copies nothing; `-n` would fail the unit on each file it skips.
  systemd.user.services.domicile-extensions = {
    description = "Writable copies of the browser extensions domicile loads";
    wantedBy = [ "default.target" ];
    serviceConfig = {
      Type = "oneshot";
      ExecStartPre = "${pkgs.coreutils}/bin/mkdir -p %h/.local/share/domicile/extensions";
      ExecStart = lib.mapAttrsToList (
        name: source: "${pkgs.coreutils}/bin/cp -r --update=none --no-preserve=mode ${source}/. %h/${extensionDirs.${name}}"
      ) extensions;
    };
  };

  services.domicile-greeter = {
    enable = true;
    shell = ./domicile-greeter.js;
    settings = desk;
    command = [
      (lib.getExe' config.programs.domicile.package "domicile")
      "${./domicile-shell.js}"
      "--config"
      "/etc/domicile/phone.json"
    ];
    username = "lillecarl";
  };

  environment.etc."domicile/phone.json".text = builtins.toJSON desk;

  # The phone's own apps: app modules built in domicile-svelte's mobile/apps/
  # and shared/terminal.
  # Domicile serves every file in a module's directory, so each gets one
  # of its own, apart from its desktop entry.
  environment.systemPackages = [
    apps.camera
    apps.phone
    apps.messages
    apps.nfc
    apps.terminal
    spotify
    pkgs.papirus-icon-theme
    # gio: the Files app trashes, renames, copies and moves with it.
    pkgs.glib
    # The phone shell's Browser: domicile's own mark.
    (pkgs.runCommand "domicile-browser-icon" { } ''
      install -Dm644 ${./icons/domicile-browser.svg} $out/share/icons/hicolor/scalable/apps/domicile-browser.svg
      install -Dm644 ${./icons/domicile-nfc.svg} $out/share/icons/hicolor/scalable/apps/domicile-nfc.svg
    '')
  ];

  # logind's default powers the phone off on a press. The phone shell owns a
  # press (lock and darken, or light), so logind ignores it; a long press
  # still powers off.
  services.logind.settings.Login = {
    HandlePowerKey = "ignore";
    HandlePowerKeyLongPress = "poweroff";
  };

  users.users.lillecarl.extraGroups = [ "domicile" ];
}
