# Domicile, a Wayland desktop whose compositor is Chromium. greetd's login
# screen on tty1 is a domicile desktop too; a console login on tty2 still
# starts domicile (./home/domicile.nix), as the way in if greetd fails.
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
  ];

  # A fish login shell, for the environment the tty2 login gives; the tty2
  # hook in ./home/domicile.nix tests XDG_VTNR, so it stays out of this.
  services.domicile-greeter = {
    enable = true;
    username = "lillecarl";
    command = [
      "${pkgs.writeTextFile {
        name = "domicile-session";
        executable = true;
        text = ''
          #!${config.programs.fish.package}/bin/fish --login
          set -l shell ~/Code/domicile-svelte/shell/dist/shell.js
          test -f $shell; or set shell ~/.config/domicile/shell.js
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
