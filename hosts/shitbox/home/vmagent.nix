{
  lib,
  pkgs,
  ...
}:
let
  vmagent = lib.getExe pkgs.vmagent;
in
{
  # Each agent port takes one connection. The proxy holds both and serves
  # any number of `vmagent` clients on $XDG_RUNTIME_DIR/vmagent/*.sock,
  # which the CLI uses by default.
  systemd.user.services.vmagent-proxy = {
    Unit.Description = "Share the Windows VM's agent ports among vmagent clients";
    Service = {
      ExecStart = "${vmagent} proxy";
      Restart = "always";
      RestartSec = 5;
    };
    Install.WantedBy = [ "default.target" ];
  };

  # The Windows VM's GPU on domicile's hardware dashboard. While the VM runs,
  # the guest's agent answers on the metrics serial port, and this writes a
  # sample a second into $XDG_RUNTIME_DIR/domicile-metrics/vm-rtx3060. The
  # host cannot read the card itself while vfio-pci holds it.
  systemd.user.services.vmagent-metrics = {
    Unit.Description = "Publish the Windows VM's GPU state for domicile";
    Service = {
      ExecStart = "${vmagent} metrics";
      Restart = "always";
      RestartSec = 5;
    };
    Install.WantedBy = [ "default.target" ];
  };
}
