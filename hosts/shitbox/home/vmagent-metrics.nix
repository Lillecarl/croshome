{
  lib,
  pkgs,
  ...
}:
{
  # The Windows VM's GPU on domicile's hardware dashboard. While the VM runs,
  # the guest's agent answers on the metrics serial port, and this writes a
  # sample a second into $XDG_RUNTIME_DIR/domicile-metrics/vm-rtx3060. The
  # host cannot read the card itself while vfio-pci holds it.
  systemd.user.services.vmagent-metrics = {
    Unit.Description = "Publish the Windows VM's GPU state for domicile";
    Service = {
      ExecStart = "${lib.getExe pkgs.vmagent} metrics";
      Restart = "always";
      RestartSec = 5;
    };
    Install.WantedBy = [ "default.target" ];
  };
}
