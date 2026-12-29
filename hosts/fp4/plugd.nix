# plugd's system instance: the NFC reader for Domicile apps, handed over
# from Android in Waydroid on Acquire (pkgs/plugd/plugins/nfc), and the
# battery log in /var/lib/plugd/plugd.sqlite (pkgs/plugd/plugins/power),
# ID cards and passports read through that reader (pkgs/plugd/plugins/emrtd),
# every vibration's strength (pkgs/plugd/plugins/haptics), and the
# WireGuard tunnels for the shell's panel (pkgs/plugd/plugins/wireguard),
# and what draws the battery (pkgs/plugd/plugins/energy).
{
  config,
  lib,
  pkgs,
  ...
}:
{
  imports = [ ../../modules/nixos/plugd.nix ];

  services.plugd.system = {
    enable = true;
    plugins = ps: [
      ps.nfc
      ps.power
      ps.emrtd
      ps.haptics
      ps.wireguard
      ps.energy
    ];
    # Info lines: the charger's PPS steps, heat levels and replugs.
    verbose = 1;
    settings.nfc.waydroid = lib.getExe' config.virtualisation.waydroid.package "waydroid";
    settings.wireguard = {
      wg = lib.getExe' pkgs.wireguard-tools "wg";
      ip = lib.getExe' pkgs.iproute2 "ip";
      nmcli = lib.getExe' config.networking.networkmanager.package "nmcli";
    };
    # The battery rests at 80 % on the charger (croshome#29).
    settings.power = {
      # ShipMode powers off through it, after arming the charger (#38).
      systemctl = lib.getExe' config.systemd.package "systemctl";
      charge_limit = 80;
      # The kernel's percentage is the terminal voltage on a straight line;
      # plugd reads the cell's OCV table instead (croshome#48). 0.11 Ω:
      # 4.350 -> 4.134 V when 1.96 A stopped, measured 2026-12-28 (the
      # gauge read 0.98 A before kernel patch 0050 doubled its scale).
      battery_profile = "fairphone-fp4";
      battery_resistance_uohm = 110000;
      # The cell's float voltage is 4.4 V; stock firmware drops it to 4.1 V
      # at 45 °C (qg-batterydata-fp4-veken-4360mah.dtsi).
      heat_guard = true;
      # Stock firmware charges at 0.78 A from 5 to 12 °C and not below
      # 5 °C (lagoon-fp4.dtsi JEITA ranges); plugd's defaults match.
      cold_guard = true;
      skin_zone = "chg-skin-thermal";
      ceiling_uv = 4350000;
      hot_ceiling_uv = 4100000;
      # The charger itself stops at the ceiling, even with plugd down.
      float_voltage_uv = 4350000;
      pps = true;
      # Fairphone's own sink caps stop at 1.5 A for 9 V (lagoon-fp4.dtsi).
      pps_current_ua = 1500000;
      # A PD charger can stay off after a reboot until the cable is pulled.
      replug_port = "port0";
      # Power bank mode supplies power on the same port, down to 20 %.
      power_bank_port = "port0";
    };
  };

  # A killed plugd runs no stop hook, and one that does not come back would
  # leave inhibit-charge or force-discharge set: hand charging back here.
  # A plugd that does start resets a left hold itself (croshome#43).
  systemd.services.plugd.serviceConfig.ExecStopPost = "-${pkgs.runtimeShell} -c 'echo auto > /sys/class/power_supply/pm7250b-charger/charge_behaviour'";
}
