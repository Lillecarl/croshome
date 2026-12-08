# CUDA builds for the RTX 3060 while the gaming VM is off (./vfio.nix).
# cache.nixos.org carries no unfree CUDA builds; the NixOS CUDA team's cache
# does. User chose to trust it (2026-12-08).
{ lib, ... }:
let
  url = "https://cache.nixos-cuda.org";
in
{
  nix.settings.extra-trusted-public-keys = [
    "cache.nixos-cuda.org:74DUi4Ye579gUqzH4ziL9IyiJBlDpMRn9MBN8oNan9M="
  ];

  services.pynixd.settings.stores.nixos-cuda = {
    type = "http-binary-cache";
    inherit url;
  };

  # Same priority as ./pynixd.nix's list, so the two merge.
  specialisation.nix-daemon.configuration.nix.settings.extra-substituters = lib.mkOverride 40 [
    url
  ];
}
