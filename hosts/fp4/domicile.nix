# Domicile is the phone's desktop: greetd's login screen is a domicile desk
# with domicile-svelte's phone greeter, and the session runs its phone shell.
# Both bundles are built in ~/Code/domicile-svelte (`bun run build`) and
# copied here: mobile/dist/shell.js as ./domicile-shell.js and
# mobile-greeter/dist/greeter.js as ./domicile-greeter.js.
#
# Cross-built on x86_64-linux (the fork's `domicile-aarch64`): the engine
# alone is hours of compiling, far too slow under emulation.
#
# Curried because Mobile NixOS passes no specialArgs; ../../default.nix calls it.
{ domicile }:
{ config, lib, ... }:
let
  # The panel is 1080x2340 at about 410 dpi; Android draws it at 2.625. At
  # 2.5 the desk is 432x936, the size phone UIs are made for.
  # A touchscreen is no pointer input, so the pointer hides a second after
  # the desk starts and stays hidden until a mouse moves.
  desk.theme.cursor_hide_after_ms = 1000;
  # The login and the lock are a 4-digit PIN: a number pad, and the fourth
  # digit submits. The greeter and the phone shell read the same options.
  desk.shell_options = {
    pinPad = true;
    pinLength = 4;
  };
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
in
{
  imports = [
    domicile.nixosModules.default
    ../../modules/nixos/domicile-greeter.nix
  ];

  programs.domicile = {
    enable = true;
    package = domicile.packages.x86_64-linux.domicile-aarch64;
    miracast = false;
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

  # logind powered the phone off on a press. Domicile does not hear the key
  # yet (the engine lists the PMIC's key as "other"), so a press locks the
  # desk through logind, and a long press powers off.
  services.logind.settings.Login = {
    HandlePowerKey = "lock";
    HandlePowerKeyLongPress = "poweroff";
  };

  users.users.lillecarl.extraGroups = [ "domicile" ];
}
