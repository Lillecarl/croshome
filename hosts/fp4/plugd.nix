# plugd's system instance: the NFC reader for Domicile apps, handed over
# from Android in Waydroid on Acquire (pkgs/plugd/plugins/nfc), and the
# battery log in /var/lib/plugd/plugd.sqlite (pkgs/plugd/plugins/power).
{ config, lib, ... }:
{
  imports = [ ../../modules/nixos/plugd.nix ];

  services.plugd.system = {
    enable = true;
    plugins = ps: [
      ps.nfc
      ps.power
    ];
    settings.nfc.waydroid = lib.getExe' config.virtualisation.waydroid.package "waydroid";
    # The battery rests at 80 % on the charger (croshome#29).
    settings.power.charge_limit = 80;
  };
}
