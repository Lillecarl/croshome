# Widevine for domicile, for Spotify and other streaming sites. The engine
# builds with enable_widevine but ships no CDM. It loads one through
# Chromium's component hint file in its profile, which names the CDM's
# directory; here that is nixpkgs' widevine-cdm, a fixed-output download of
# Google's own (Chrome's on x86_64, the arm64 Chrome deb on aarch64).
{
  config,
  lib,
  pkgs,
  ...
}:
let
  cfg = config.programs.domicile-widevine;
  hint = pkgs.writeText "widevine-cdm-hint" (
    builtins.toJSON { Path = "${cfg.package}/share/google/chrome/WidevineCdm"; }
  );
  # domicile's engine profile: its Chromium user data directory.
  dir = "%h/.local/state/domicile/profile/WidevineCdm";
in
{
  options.programs.domicile-widevine = {
    enable = lib.mkEnableOption "the Widevine CDM for domicile's engine";
    package = lib.mkPackageOption pkgs "widevine-cdm" { };
  };

  config = lib.mkIf cfg.enable {
    systemd.user.tmpfiles.rules = [
      "d ${dir} 0700 - - -"
      "L+ ${dir}/latest-component-updated-widevine-cdm - - - - ${hint}"
    ];
  };
}
