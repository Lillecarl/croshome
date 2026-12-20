# The initrd's networkd writes /run/systemd/netif/state, and /run survives
# switch-root. With no networkd in stage 2 nothing rewrites it, so it keeps
# saying ONLINE_STATE=offline for the whole boot. timesyncd trusts that file
# and never asks a server: shitbox ran 18 days unsynced and 34 s behind.
# timesyncd counts a missing state file as online.
{
  config,
  lib,
  pkgs,
  ...
}:
let
  cfg = config.boot.initrd.dropNetworkdState;
in
{
  options.boot.initrd.dropNetworkdState.enable = lib.mkEnableOption ''
    deleting the initrd networkd's state in /run/systemd/netif early in stage 2,
    for hosts whose stage 2 runs another network manager
  '';

  config = lib.mkIf cfg.enable {
    assertions = [
      {
        assertion = !config.systemd.network.enable;
        message = "boot.initrd.dropNetworkdState would delete the state of stage 2's own networkd.";
      }
    ];

    # Not a tmpfiles rule: timesyncd starts before systemd-tmpfiles-setup.
    systemd.services.drop-initrd-networkd-state = {
      description = "Delete the initrd networkd's state";
      wantedBy = [ "sysinit.target" ];
      before = [
        "sysinit.target"
        "systemd-timesyncd.service"
      ];
      unitConfig = {
        DefaultDependencies = false;
        ConditionPathExists = "/run/systemd/netif";
      };
      serviceConfig = {
        Type = "oneshot";
        ExecStart = "${lib.getExe' pkgs.coreutils "rm"} -rf /run/systemd/netif";
      };
    };
  };
}
