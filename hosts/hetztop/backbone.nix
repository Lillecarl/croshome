# hetztop is the backbone's transit: eBGP to dynhetz and to shitbox
# (../../modules/nixos/backbone.nix), and it forwards only between their
# loopbacks. The tunnel to shitbox is ./wireguard.nix; the one to dynhetz is
# here. ../dynhetz/backbone.nix has the address plan.
{ pkgs, lib, ... }:
let
  port = 51821;
  key = "/var/lib/wireguard/wg-dynhetz.key";
  # /var/lib/wireguard-hetztop/public.key on dynhetz.
  dynhetzKey = "KMJU3trTZPqczDsRnDzDQL+hTJK5sljPJ/oWFkQKE30=";
in
{
  networking.wireguard.interfaces.wg-dynhetz = {
    ips = [ "10.44.34.1/24" ];
    listenPort = port;
    privateKeyFile = key;
    generatePrivateKeyFile = true;
    postSetup = "${lib.getExe pkgs.wireguard-tools} pubkey < ${key} > ${key}.pub";
    allowedIPsAsRoutes = false;
    peers = lib.optional (dynhetzKey != null) {
      name = "dynhetz";
      publicKey = dynhetzKey;
      endpoint = "37.27.129.237:${toString port}";
      allowedIPs = [
        "10.44.34.2/32"
        "10.44.0.1/32"
      ];
      persistentKeepalive = 25;
    };
  };

  networking.firewall.allowedUDPPorts = [ port ];

  croshome.backbone = {
    enable = true;
    asn = 4200000002;
    routerId = "10.44.0.2";
    loopback = "10.44.0.2";
    transit = true;
    peers = {
      dynhetz = {
        interface = "wg-dynhetz";
        address = "10.44.34.2";
        asn = 64512;
        accept = [ "10.44.0.1/32" ];
      };
      shitbox = {
        interface = "wg-shitbox";
        address = "10.44.33.2";
        asn = 4200000003;
        accept = [ "10.44.0.3/32" ];
      };
    };
  };
}
