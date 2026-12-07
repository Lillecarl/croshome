# Build caches that outlive any one checkout, on /srv instead of in source
# trees: cargo's per-workspace build directories (./home/cargo.nix).
{ ... }:
{
  systemd.tmpfiles.rules = [ "d /srv/cargo 0755 lillecarl users -" ];
}
