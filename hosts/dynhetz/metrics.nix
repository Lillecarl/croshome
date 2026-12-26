# What loads this machine, over time: which Claude session, which control
# group, and what pynixd does meanwhile.
{ lib, pkgs, ... }:
{
  imports = [ ../../profiles/nixos/metrics.nix ];

  services.victoriametrics.prometheusConfig.scrape_configs = [
    {
      job_name = "pynixd";
      static_configs = [ { targets = [ "127.0.0.1:8080" ]; } ];
    }
  ];

  systemd.services.hostload = {
    description = "Push CPU, memory and swap by Claude session to VictoriaMetrics";
    wantedBy = [ "multi-user.target" ];
    after = [ "victoriametrics.service" ];
    serviceConfig = {
      ExecStart = "${lib.getExe' pkgs.deskmetrics "hostload"} --url http://127.0.0.1:8428/api/v1/import/prometheus?extra_label=job=hostload";
      # Its session files are readable by their owner alone.
      User = "lillecarl";
      Restart = "always";
      RestartSec = 10;
      MemoryMax = "128M";
      CPUWeight = 20;
      Nice = 10;
    };
  };
}
