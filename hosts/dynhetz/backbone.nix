# dynhetz's end of the backbone: a tunnel to hetztop, and eBGP over it
# (../../modules/nixos/backbone.nix). hetztop passes on shitbox's loopback.
# ../hetztop/backbone.nix is the other end.
#
# Addresses: 10.44.0.0/24 holds the loopbacks (.1 dynhetz, .2 hetztop,
# .3 shitbox, .4 macbook), 10.44.34.0/24 this tunnel, 10.44.33.0/24
# hetztop-shitbox. Names: ../../modules/backbone-hosts.nix.
{ pkgs, lib, ... }:
let
  port = 51821;
  dev = "wg-hetztop";
  # /var/lib/wireguard/wg-dynhetz.key.pub on hetztop.
  hetztopKey = "4QjW8rIDLgZyCI382Z3LPKqnvDytycIoQ5aH8YX0g1I=";
in
{
  # A oneshot like ./sg1-uplink.nix's, not networking.wireguard: on networkd
  # that module cannot generate the private key.
  systemd.services.wireguard-hetztop = {
    description = "WireGuard tunnel to hetztop (backbone)";
    wantedBy = [ "multi-user.target" ];
    after = [ "network.target" ];
    serviceConfig = {
      Type = "oneshot";
      RemainAfterExit = true;
    };
    path = [
      pkgs.wireguard-tools
      pkgs.iproute2
    ];
    # public.key is world-readable: hetztop pins it.
    script = ''
      set -euo pipefail
      install -d -m 0755 /var/lib/wireguard-hetztop
      cd /var/lib/wireguard-hetztop
      if [ ! -f private.key ]; then
        (umask 077; wg genkey > private.key)
      fi
      wg pubkey < private.key > public.key
      chmod 644 public.key
      ip link show ${dev} >/dev/null 2>&1 || ip link add ${dev} type wireguard
      wg set ${dev} private-key private.key listen-port ${toString port}
      ${lib.optionalString (hetztopKey != null) ''
        wg set ${dev} peer ${hetztopKey} endpoint 65.108.150.98:${toString port} \
          persistent-keepalive 25 allowed-ips 10.44.34.1/32,10.44.0.2/32,10.44.0.3/32,10.44.0.4/32,10.44.0.5/32
      ''}
      ip link set ${dev} mtu 1420
      ip addr replace 10.44.34.2/24 dev ${dev}
      ip link set ${dev} up
    '';
  };

  networking.firewall.allowedUDPPorts = [ port ];

  croshome.backbone = {
    enable = true;
    # The ASN of this host's one BGP instance: ./kubernetes/guest-routing.nix.
    asn = 64512;
    loopback = "10.44.0.1";
    peers.hetztop = {
      interface = "wg-hetztop";
      address = "10.44.34.1";
      asn = 4200000002;
      accept = [
        "10.44.0.2/32"
        "10.44.0.3/32"
        "10.44.0.4/32"
        "10.44.0.5/32"
      ];
    };
  };
}
