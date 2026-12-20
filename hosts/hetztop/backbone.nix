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
  macbookPort = 51822;
  # wg-dynhetz's key: two interfaces may share one, and the macbook pins it.
  macbookKey = key;
  fp4Port = 51823;
  # /var/lib/wireguard/backbone.key.pub on the phone, which makes its key on
  # first boot.
  fp4Key = "Uq4KUlVW/CUhlZPCPEBkp0/b+mUqTahdC1W5zSTy108=";
  names = import ../../modules/backbone-hosts.nix;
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

  # The macbook dials in from wherever it is. It has no BGP (nix-darwin has no
  # FRR), so it is a leaf: staticd routes its /32 here and BGP passes it on.
  networking.wireguard.interfaces.wg-macbook = {
    listenPort = macbookPort;
    privateKeyFile = macbookKey;
    allowedIPsAsRoutes = false;
    peers = [
      {
        name = "macbook";
        # wg-backbone-key in secrets/sops/hosts/macbook.yaml.
        publicKey = "l/NyS9u5ZxHAehWx5CFrfQXiwXHeGZb6hBg9zEe5vA4=";
        allowedIPs = [ "${names.hosts.macbook.address}/32" ];
      }
    ];
  };

  # The phone dials in over mobile data or whatever WiFi it is on: a leaf, as
  # the macbook is. It pins the same server key (../fp4/backbone.nix).
  networking.wireguard.interfaces.wg-fp4 = {
    listenPort = fp4Port;
    privateKeyFile = key;
    allowedIPsAsRoutes = false;
    peers = lib.optional (fp4Key != null) {
      name = "fp4";
      publicKey = fp4Key;
      allowedIPs = [ "${names.hosts.fp4.address}/32" ];
    };
  };

  # macOS has no /etc/hosts option, so the macbook asks here for
  # `*.bb.internal` (/etc/resolver). Only on the loopback, only from the tunnel.
  services.dnsmasq = {
    enable = true;
    resolveLocalQueries = false;
    settings = {
      listen-address = names.hosts.hetztop.address;
      bind-dynamic = true;
      no-resolv = true;
      no-hosts = true;
      local = "/${names.domain}/";
      host-record = lib.mapAttrsToList (n: h: "${n}.${names.domain},${h.address}") names.hosts;
    };
  };
  networking.firewall.interfaces.wg-macbook = {
    allowedUDPPorts = [ 53 ];
    allowedTCPPorts = [ 53 ];
  };

  networking.firewall.allowedUDPPorts = [
    port
    macbookPort
    fp4Port
  ];

  croshome.backbone = {
    leaves.macbook = {
      interface = "wg-macbook";
      inherit (names.hosts.macbook) address;
    };
    leaves.fp4 = {
      interface = "wg-fp4";
      inherit (names.hosts.fp4) address;
    };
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
