# Metrics: VictoriaMetrics single-node, scraping node_exporter and itself.
# Loopback only. Custom exporters either serve `/metrics` and get a scrape job
# here, or push to http://127.0.0.1:8428/api/v1/import/prometheus.
#
# Sized for a desktop that must not notice it: one scrape every 30s, a hard
# memory cap, and the lowest CPU and IO priority. About 1 MB a day for
# node_exporter's series.
#
# deskmetrics pushes what domicile-svelte's system monitor reads, every 2s.
# A user service: it reads $XDG_RUNTIME_DIR/domicile-metrics, which
# vmagent-metrics fills with the Windows VM's GPU.
{ lib, pkgs, ... }:
let
  vm = "127.0.0.1:8428";
  node = "127.0.0.1:9100";
in
{
  services.victoriametrics = {
    enable = true;
    listenAddress = vm;
    retentionPeriod = "1y";
    extraOptions = [
      # VictoriaMetrics sizes its caches from this, not from MemoryMax below.
      "-memory.allowedBytes=192MiB"
      "-search.maxConcurrentRequests=2"
      "-loggerLevel=WARN"
    ];
    prometheusConfig = {
      global.scrape_interval = "30s";
      scrape_configs = [
        {
          job_name = "node";
          static_configs = [ { targets = [ node ]; } ];
        }
        {
          job_name = "victoriametrics";
          scrape_interval = "60s";
          static_configs = [ { targets = [ vm ]; } ];
        }
      ];
    };
  };

  services.prometheus.exporters.node = {
    enable = true;
    listenAddress = "127.0.0.1";
    port = 9100;
  };

  systemd.services = {
    victoriametrics.serviceConfig = {
      MemoryMax = "384M";
      CPUWeight = 20;
      IOSchedulingClass = "idle";
      Nice = 10;
    };
    prometheus-node-exporter.serviceConfig = {
      MemoryMax = "64M";
      CPUWeight = 20;
      Nice = 10;
    };
  };

  systemd.user.services.deskmetrics = {
    description = "Push the system monitor's counters to VictoriaMetrics";
    wantedBy = [ "default.target" ];
    unitConfig.ConditionUser = "lillecarl";
    serviceConfig = {
      ExecStart = "${lib.getExe pkgs.deskmetrics} --url http://${vm}/api/v1/import/prometheus?extra_label=job=desk";
      Restart = "always";
      RestartSec = 10;
      MemoryMax = "64M";
      CPUWeight = 20;
      Nice = 10;
    };
  };
}
