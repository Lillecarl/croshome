# Cargo's intermediate artifacts go to /srv/cargo, one directory per
# workspace, not into each checkout's `target/`. A workspace's `target/` keeps
# only the final binaries. ../build-caches.nix makes the directory.
{ ... }:
{
  home.file.".cargo/config.toml".text = ''
    [build]
    build-dir = "/srv/cargo/{workspace-path-hash}"
  '';
}
