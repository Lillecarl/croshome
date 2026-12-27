# plugd's system instance: the NFC reader for Domicile apps, handed over
# from Android in Waydroid on Acquire (pkgs/plugd/plugins/nfc).
{ config, lib, ... }:
{
  imports = [ ../../modules/nixos/plugd.nix ];

  services.plugd.system = {
    enable = true;
    plugins = ps: [ ps.nfc ];
    settings.nfc.waydroid = lib.getExe' config.virtualisation.waydroid.package "waydroid";
  };
}
