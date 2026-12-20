# The domicile session, from an aarch64 build that already exists.
#
# Evaluating domicile's own `domicile-aarch64` here would name a different
# derivation and rebuild Chromium. `storePath` takes the finished output by
# path and evaluates nothing. `builtins.fetchClosure` would also fetch it, but
# it reads only http(s) caches, and shitbox holds the build behind ssh:
#
#   nix copy --from ssh-ng://shitbox --no-check-sigs <storePath below>
{ domicileModule }:
{
  lib,
  pkgs,
  ...
}:
let
  path = /nix/store/32vjydpg9933kwrx4817dy0krdyn76g8-domicile-aarch64-unknown-linux-gnu-0.0.0;
  package = lib.toDerivation (builtins.storePath path) // {
    version = "0.0.0";
    providedSessions = [ "domicile" ];
    meta.mainProgram = "domicile";
  };
in
{
  # The module's own package default is never forced, so its argument is empty.
  imports = [ (import domicileModule { domicilePackages = { }; }) ];

  programs.domicile = {
    enable = true;
    inherit package;
    miracast = false;
  };
  xdg.portal.enable = true;
  users.users.lillecarl.extraGroups = [ "domicile" ];

  # zink, not virgl: Chromium's ANGLE refuses ES 3.0 on virgl here and the
  # desk falls back to software. Its own Vulkan backend refuses it too.
  macdesk.session = lib.concatStringsSep " " [
    (lib.getExe' pkgs.coreutils "env")
    "MESA_LOADER_DRIVER_OVERRIDE=zink"
    (lib.getExe package)
    "${package}/libexec/domicile/shells/manganese/shell.js"
    "--config"
    "${pkgs.writeText "domicile.json" (
      builtins.toJSON {
        # A Retina panel. Domicile lights a display at scale 1 unless told.
        output.profiles = [
          {
            name = "macbook";
            displays = [
              {
                display = "Virtual-1";
                scale = 2;
              }
            ];
          }
        ];
      }
    )}"
  ];
}
