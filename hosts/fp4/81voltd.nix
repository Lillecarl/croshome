{
  config,
  lib,
  pkgs,
  ...
}:
{
  config = lib.mkMerge [
    {
      nixpkgs.overlays = [
        (final: _prev: {
          # From nixpkgs after this pin (pkgs/by-name).
          # Mobile NixOS's own qrtr (2020) has no pkg-config file; only
          # 81voltd gets the newer one, the modem services keep theirs.
          "81voltd" = final.callPackage ./pkgs/81voltd.nix {
            qrtr = final.callPackage ./pkgs/qrtr.nix { };
          };
        })
      ];
    }
    # The active H3G SE profile already enables the modem's IMS.
    (lib.mkIf (config.croshome.volte.ims == "81voltd") {
      systemd.services."81voltd" = {
        description = "IMS Data service on QMI/QRTR";
        after = [ "ModemManager.service" ];
        bindsTo = [ "ModemManager.service" ];
        wantedBy = [ "ModemManager.service" ];
        environment.G_MESSAGES_DEBUG = "all";
        serviceConfig = {
          ExecStart = lib.getExe pkgs."81voltd";
          Restart = "on-failure";
        };
      };
    })
  ];
}
