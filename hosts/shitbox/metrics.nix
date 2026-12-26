# deskmetrics pushes what domicile-svelte's system monitor reads, every 2s.
# A user service: it reads $XDG_RUNTIME_DIR/domicile-metrics, which
# vmagent-metrics fills with the Windows VM's GPU.
{ lib, pkgs, ... }:
{
  imports = [ ../../profiles/nixos/metrics.nix ];

  systemd.user.services.deskmetrics = {
    description = "Push the system monitor's counters to VictoriaMetrics";
    wantedBy = [ "default.target" ];
    unitConfig.ConditionUser = "lillecarl";
    serviceConfig = {
      ExecStart = "${lib.getExe pkgs.deskmetrics} --url http://127.0.0.1:8428/api/v1/import/prometheus?extra_label=job=desk";
      Restart = "always";
      RestartSec = 10;
      MemoryMax = "64M";
      CPUWeight = 20;
      Nice = 10;
    };
  };
}
