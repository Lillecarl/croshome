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
  vivarium.memory = lib.mkDefault "6144M";
  # The kernel has no legacy iptables, which the other build of Waydroid calls.
  networking.nftables.enable = true;
  virtualisation.waydroid.enable = true;
  environment.etc."waydroid-extra/images".source = pkgs.callPackage ./images.nix { };

  users.users.alice = {
    isNormalUser = true;
    uid = 1000;
  };

  # A copy: the container does not see /nix/store.
  systemd.services.waydroid-overlay = {
    before = [ "waydroid-container.service" ];
    requiredBy = [ "waydroid-container.service" ];
    after = [ "waydroid-init.service" ];
    serviceConfig.Type = "oneshot";
    script = ''
      overlay=/var/lib/waydroid/overlay
      mkdir -p $overlay/vendor $overlay/system
      cp -r --no-preserve=mode ${waydroid.hwcomposer}/. $overlay/vendor
      cp -r --no-preserve=mode ${waydroid.keyboard}/. $overlay/system
    '';
  };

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
