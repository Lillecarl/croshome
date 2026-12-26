# Metrics: VictoriaMetrics single-node, scraping node_exporter and itself.
# Loopback only. Custom exporters either serve `/metrics` and get a scrape job
# in their host's file, or push to
# http://127.0.0.1:8428/api/v1/import/prometheus.
#
# Sized for a machine that must not notice it: one scrape every 30s, a hard
# memory cap, and the lowest CPU and IO priority. About 1 MB a day for
# node_exporter's series.
_:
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
}
