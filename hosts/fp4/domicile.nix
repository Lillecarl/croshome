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
    command = [
      (lib.getExe' config.programs.domicile.package "domicile")
      "${./domicile-shell.js}"
    ];
    username = "lillecarl";
  };

  users.users.lillecarl.extraGroups = [ "domicile" ];
}
