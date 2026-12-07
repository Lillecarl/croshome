# Domicile as a login session, beside Plasma Mobile until domicile-svelte has
# a mobile shell: SDDM still logs in to Plasma Mobile, and
# `services.displayManager.defaultSession = "domicile"` switches.
#
# Cross-built on x86_64-linux (the fork's `domicile-aarch64`): the engine
# alone is hours of compiling, far too slow under emulation.
#
# Curried because Mobile NixOS passes no specialArgs; ../../default.nix calls it.
{ domicile }:
{ ... }:
{
  imports = [ domicile.nixosModules.default ];

  programs.domicile = {
    enable = true;
    package = domicile.packages.x86_64-linux.domicile-aarch64;
    miracast = false;
  };

  users.users.lillecarl.extraGroups = [ "domicile" ];
}
