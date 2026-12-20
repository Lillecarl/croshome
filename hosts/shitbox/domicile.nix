# Domicile, a Wayland desktop whose compositor is Chromium. greetd's login
# screen on tty1 is a domicile desktop too. A console login on another tty
# gives a plain shell: the way in if greetd fails.
{
  config,
  inputs,
  pkgs,
  ...
}:
{
  imports = [
    inputs.domicile.nixosModules.default
    ../../modules/nixos/domicile-greeter.nix
    ../../modules/nixos/domicile-widevine.nix
  ];

  programs.domicile-widevine.enable = true;

  # A fish login shell, for the environment a console login gets. The
  # Svelte shell from its checkout while it is developed there (`bun run
  # build` in ~/Code/domicile-svelte); this repository's bootstrap shell when
  # it is not built. A middle click on a page scrolls it by the pointer, as
  # on Windows: Chromium leaves that off on Linux.
  services.domicile-greeter = {
    enable = true;
    username = "lillecarl";
    settings.input.keyboard.keymaps = import ../../home/linux/domicile/keymaps.nix;
    # The session script below turns it into --domicile-debug-insecure.
    debugEnv = [ "DOMICILE_DEBUG_INSECURE=1" ];
    command = [
      "${pkgs.writeTextFile {
        name = "domicile-session";
        executable = true;
        text = ''
          #!${config.programs.fish.package}/bin/fish --login
          set -l shell ~/Code/domicile-svelte/desktop/shell/dist/shell.js
          test -f $shell; or set shell ~/.config/domicile/shell.js
          set -gx DOMICILE_ENGINE_ARGS --enable-blink-features=MiddleClickAutoscroll
          # The greeter's Debug mode: devtools may then run script in pages.
          if test "$DOMICILE_DEBUG_INSECURE" = 1
            set DOMICILE_ENGINE_ARGS "$DOMICILE_ENGINE_ARGS --domicile-debug-insecure"
          end
          exec domicile $shell
        '';
      }}"
    ];
  };

  programs.domicile = {
    enable = true;
    # Casting to TVs opens TCP 7236 and runs Avahi.
    miracast = false;
  };

  # greetd turns on services.graphical-desktop, whose speech-dispatcher is
  # the one default this desktop lacked: 714 MiB of voices.
  services.speechd.enable = false;

  # Its compositor and engine, prebuilt for each `release`.
  nix.settings = {
    extra-substituters = [ "https://packages.domicile-desktop.com/nix" ];
    extra-trusted-public-keys = [
      "packages.domicile-desktop.com-1:iAulr298MtC52WMi2GPI8bqPEvOXHoQtSRAGOo0ny90="
    ];
  };

  # The group's pam_limits let the frame threads raise their priority.
  users.users.lillecarl.extraGroups = [ "domicile" ];
}
