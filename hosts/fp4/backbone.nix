# The phone's end of the backbone: a leaf of hetztop
# (../hetztop/backbone.nix), as the macbook is. No BGP; the tunnel's one
# route covers every loopback, so shitbox reaches the phone at 10.44.0.5
# from wherever both are.
#
# The private key never leaves the phone: ./backbone-key.py makes it on
# first start. Its public half goes into hetztop's `fp4Key`.
#
# Some networks (a train's WiFi, 2026-12-29) drop UDP to 51823. hetztop
# redirects UDP 443 and 53 on its public address to the same port, so
# backbone-443 and backbone-53 are the same tunnel through those ports.
# All three are NetworkManager profiles, so the shell's network panel lists
# and switches them through plugd's wireguard plugin; it takes the others
# down when one comes up, as they hold the same address. Only backbone-443
# starts by itself: it worked on that WiFi (croshome#67), and UDP 443 passes
# where QUIC does. backbone (51823) and backbone-53 are the fallbacks.
{ pkgs, lib, ... }:
let
  names = import ../../modules/backbone-hosts.nix;
  key = "/var/lib/wireguard/backbone.key";
  env = "/run/backbone-key/env";
  # /var/lib/wireguard/wg-dynhetz.key.pub on hetztop; its wg-fp4 shares
  # that key.
  hetztop = "4QjW8rIDLgZyCI382Z3LPKqnvDytycIoQ5aH8YX0g1I=";
  others = lib.filterAttrs (n: _: n != "fp4") names.hosts;
  tunnels = {
    backbone = 51823;
    backbone-443 = 443;
    backbone-53 = 53;
  };
  profile = name: port: {
    connection = {
      id = name;
      type = "wireguard";
      interface-name = name;
      autoconnect = name == "backbone-443";
    };
    wireguard.private-key = "$BACKBONE_KEY";
    "wireguard-peer.${hetztop}" = {
      endpoint = "65.108.150.98:${toString port}";
      allowed-ips = "10.44.0.0/24;";
      # Mobile data sits behind carrier NAT, which drops an idle mapping.
      persistent-keepalive = 25;
    };
    ipv4 = {
      method = "manual";
      address1 = "${names.hosts.fp4.address}/32";
    };
    ipv6.method = "disabled";
  };
  backboneKey = pkgs.writers.writePython3Bin "backbone-key" {
    # ruff formats it, to 88 columns.
    flakeIgnore = [ "E501" ];
  } (builtins.readFile ./backbone-key.py);
in
{
  networking.networkmanager.ensureProfiles = {
    profiles = lib.mapAttrs profile tunnels;
    environmentFiles = [ env ];
  };

  systemd.services.backbone-key = {
    description = "The backbone tunnel's key, for NetworkManager's profiles";
    requiredBy = [ "NetworkManager-ensure-profiles.service" ];
    before = [ "NetworkManager-ensure-profiles.service" ];
    serviceConfig = {
      Type = "oneshot";
      RemainAfterExit = true;
      RuntimeDirectory = "backbone-key";
      RuntimeDirectoryMode = "0700";
      ExecStart = "${lib.getExe backboneKey} ${key} ${env} ${lib.getExe' pkgs.wireguard-tools "wg"}";
    };
  };

  networking.hosts = {
    ${names.hosts.fp4.address} = [ "fp4.${names.domain}" ];
  }
  // lib.mapAttrs' (n: h: lib.nameValuePair h.address [ "${n}.${names.domain}" n ]) others;
}
