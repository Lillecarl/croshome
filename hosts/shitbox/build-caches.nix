# Build caches that outlive any one checkout, on /srv instead of in source
# trees: cargo's per-workspace build directories (./home/cargo.nix), and the
# domicile fork's incremental builds, run as one user by its runner.
{ inputs, ... }:
{
  imports = [ inputs.domicile.nixosModules.local-build ];

  systemd.tmpfiles.rules = [ "d /srv/cargo 0755 lillecarl users -" ];

  services.domicile-build-runner = {
    enable = true;
    users = [ "lillecarl" ];
  };

  # An engine build fills all 12 CPUs for hours; at normal weight it held CPU
  # pressure at 65% against the desk (2026-12-13). Idle weight runs it only on
  # time the desk leaves over. A cgroup property, so a reload applies it to a
  # job already running.
  systemd.services.domicile-build-runner.serviceConfig = {
    CPUWeight = "idle";
    IOWeight = 10;
    Nice = 19;
  };
}
