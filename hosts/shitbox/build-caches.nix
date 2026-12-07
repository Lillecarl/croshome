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
}
