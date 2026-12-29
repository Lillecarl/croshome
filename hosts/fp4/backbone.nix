# The phone's end of the backbone: a leaf of hetztop
# (../hetztop/backbone.nix), as the macbook is. No BGP; the tunnel's one
# route covers every loopback, so shitbox reaches the phone at 10.44.0.5
# from wherever both are.
#
# The private key never leaves the phone: the module makes it on first start.
# Its public half goes into hetztop's `fp4Key`.
#
# Some networks (a train's WiFi, 2026-12-29) drop UDP to 51823. hetztop
# redirects UDP 443 and 53 on its public address to the same port, so
# backbone-443 and backbone-53 are the same tunnel through those ports. They
# do not start at boot, and only one of the three runs at a time:
#
#   sudo systemctl start wireguard-backbone-443.target   # or -53
#   sudo systemctl start wireguard-backbone.target       # back to 51823
{ pkgs, lib, ... }:
let
  names = import ../../modules/backbone-hosts.nix;
  key = "/var/lib/wireguard/backbone.key";
  others = lib.filterAttrs (n: _: n != "fp4") names.hosts;
  tunnels = {
    backbone = 51823;
    backbone-443 = 443;
    backbone-53 = 53;
  };
  tunnel = name: port: {
    ips = [ "${names.hosts.fp4.address}/32" ];
    privateKeyFile = key;
    generatePrivateKeyFile = name == "backbone";
    postSetup = lib.optionalString (
      name == "backbone"
    ) "${lib.getExe pkgs.wireguard-tools} pubkey < ${key} > ${key}.pub";
    peers = [
      {
        name = "hetztop";
        # /var/lib/wireguard/wg-dynhetz.key.pub on hetztop; its wg-fp4 shares
        # that key.
        publicKey = "4QjW8rIDLgZyCI382Z3LPKqnvDytycIoQ5aH8YX0g1I=";
        endpoint = "65.108.150.98:${toString port}";
        allowedIPs = [ "10.44.0.0/24" ];
        # Mobile data sits behind carrier NAT, which drops an idle mapping.
        persistentKeepalive = 25;
      }
    ];
  };
  alternates = lib.removeAttrs tunnels [ "backbone" ];
in
{
  networking.wireguard.interfaces = lib.mapAttrs tunnel tunnels;

  # Each tunnel holds the same address and route: starting one stops the
  # others, and its peer unit with it (the peer requires its interface).
  systemd.services = lib.mapAttrs' (
    name: _:
    lib.nameValuePair "wireguard-${name}" {
      conflicts = map (other: "wireguard-${other}.service") (lib.attrNames (lib.removeAttrs tunnels [ name ]));
    }
  ) tunnels;
  systemd.targets = lib.mapAttrs' (
    name: _: lib.nameValuePair "wireguard-${name}" { wantedBy = lib.mkForce [ ]; }
  ) alternates;

  # The module owns the interfaces; NetworkManager would only list them.
  networking.networkmanager.unmanaged = lib.attrNames tunnels;

  networking.hosts = {
    ${names.hosts.fp4.address} = [ "fp4.${names.domain}" ];
  }
  // lib.mapAttrs' (n: h: lib.nameValuePair h.address [ "${n}.${names.domain}" n ]) others;
}
