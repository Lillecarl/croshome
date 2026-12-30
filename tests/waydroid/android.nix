# Waydroid with our hwcomposer and keyboard, on software rendering.
#
# The guest starts `waydroid-session` in alice's user manager once its
# compositor listens on $WAYLAND_DISPLAY.
{ waydroid }:
{
  config,
  pkgs,
  lib,
  ...
}:
{
  imports = [ (import ../../hosts/fp4/waydroid-keyboard.nix waydroid) ];

  vivarium.memory = lib.mkDefault "6144M";
  # The kernel has no legacy iptables, which the other build of Waydroid calls.
  networking.nftables.enable = true;
  virtualisation.waydroid.enable = true;
  environment.etc."waydroid-extra/images".source = pkgs.callPackage ./images.nix { };

  users.users.alice = {
    isNormalUser = true;
    uid = 1000;
  };

  systemd.services.waydroid-keyboard.after = [ "waydroid-init.service" ];

  systemd.services.waydroid-init = {
    before = [ "waydroid-container.service" ];
    requiredBy = [ "waydroid-container.service" ];
    serviceConfig = {
      Type = "oneshot";
      RemainAfterExit = true;
      ExecStart = "${lib.getExe config.virtualisation.waydroid.package} init";
    };
  };

  systemd.user.services.waydroid-session = {
    environment.WAYLAND_DISPLAY = lib.mkDefault "wayland-1";
    serviceConfig = {
      # Waydroid mounts the sound server's socket and fails without one.
      ExecStartPre = "${pkgs.coreutils}/bin/install -D /dev/null %t/pulse/native";
      ExecStart = "${lib.getExe config.virtualisation.waydroid.package} session start";
    };
  };
}
