# The phone's end of the backbone: a leaf of hetztop
# (../hetztop/backbone.nix), as the macbook is. No BGP; the tunnel's one
# route covers every loopback, so shitbox reaches the phone at 10.44.0.5
# from wherever both are.
#
# The private key never leaves the phone: the module makes it on first start.
# Its public half goes into hetztop's `fp4Key`.
{ pkgs, lib, ... }:
let
  names = import ../../modules/backbone-hosts.nix;
  key = "/var/lib/wireguard/backbone.key";
  others = lib.filterAttrs (n: _: n != "fp4") names.hosts;
in
{
  networking.wireguard.interfaces.backbone = {
    ips = [ "${names.hosts.fp4.address}/32" ];
    privateKeyFile = key;
    generatePrivateKeyFile = true;
    postSetup = "${lib.getExe pkgs.wireguard-tools} pubkey < ${key} > ${key}.pub";
    peers = [
      {
        name = "hetztop";
        # /var/lib/wireguard/wg-dynhetz.key.pub on hetztop; its wg-fp4 shares
        # that key.
        publicKey = "4QjW8rIDLgZyCI382Z3LPKqnvDytycIoQ5aH8YX0g1I=";
        endpoint = "65.108.150.98:51823";
        allowedIPs = [ "10.44.0.0/24" ];
        # Mobile data sits behind carrier NAT, which drops an idle mapping.
        persistentKeepalive = 25;
      }
    ];
  };

  # The module owns the interface; NetworkManager would only list it.
  networking.networkmanager.unmanaged = [ "backbone" ];

  networking.hosts = {
    ${names.hosts.fp4.address} = [ "fp4.${names.domain}" ];
  }
  // lib.mapAttrs' (n: h: lib.nameValuePair h.address [ "${n}.${names.domain}" n ]) others;
}
