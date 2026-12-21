# SSH to SG1's hosts as an internet host (solid-kubernetes RFC-021, "Operator
# access"): each host's public /128 in SG1's egress /64 (solid-kubernetes
# environments/sg1/edge.nix, `vm.egress6`). Their host-e-300 admits SSH from
# this host's IPv4 and /64 only. The out-of-band path is ./wireguard.nix.
{ lib, ... }:
let
  egress6 = "2a01:4f9:c01f:7989";
  names = {
    "1" = "sg1-n1";
    "2" = "sg1-n2";
    "3" = "sg1-n3";
    "4" = "gx10-1759";
    "5" = "gx10-1a5f";
    "6" = "p360-8974";
  };
  # The host keys pynixd pins, by host name ("<type> <key> root@<name>").
  hostKeys = lib.listToAttrs (
    map (
      line:
      let
        f = lib.splitString " " line;
      in
      lib.nameValuePair (lib.removePrefix "root@" (lib.elemAt f 2)) "${lib.elemAt f 0} ${lib.elemAt f 1}"
    ) (lib.filter (l: l != "") (lib.splitString "\n" (builtins.readFile ./sg1-builders.pub)))
  )
  # Not a pynixd builder, so not in ./sg1-builders.pub. Read from the host
  # on first contact over its /128, 2026-12-17.
  // {
    p360-8974 = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIMIQ0qFWEKGpabNTJ4Pn+sYYMLDATmcGSdtN4eGwPXAl";
  };
  # SG1's edge VM (solid-kubernetes environments/sg1/nixos/hosts/sg1-edge.nix)
  # on its primary /64, not the egress /64. Its primary IPv4's port 22 is
  # pynixd's, forwarded. Read on 2026-12-21 from dynhetz and from sg1-n1;
  # both paths gave this key.
  edge = {
    address = "2a01:4f9:c015:5640::1";
    publicKey = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIIaohmywuorKmYsrDe3DbJtECH2TYLsr8NTg9FzngGX4";
  };
in
{
  programs.ssh.knownHosts =
    lib.mapAttrs' (
      n: name:
      lib.nameValuePair name {
        hostNames = [
          name
          "${egress6}::${n}"
        ];
        publicKey = hostKeys.${name};
      }
    ) names
    // {
      sg1-edge = {
        hostNames = [
          "sg1-edge"
          edge.address
        ];
        inherit (edge) publicKey;
      };
    };
  programs.ssh.extraConfig =
    lib.concatStrings (
      lib.mapAttrsToList (n: name: ''
        Host ${name}
          HostName ${egress6}::${n}
          User root
      '') names
    )
    + ''
      Host sg1-edge
        HostName ${edge.address}
        User root
    '';
}
