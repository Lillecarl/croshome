# Public apps on dynhetz, behind ../../modules/nixos/gate.nix: a dex of this
# host's own at dex.dh.lillecarl.com, and T3 Code at t3.dh.lillecarl.com.
# Not *.dynhetz.lillecarl.com: those names are ./dev-proxy.nix's, private to
# the tunnel. Not *.lillecarl.com: hetztop's gate owns dex.lillecarl.com.
#
# Each name needs an A and an AAAA record, made by hand in Cloudflare:
#
#   dex.dh.lillecarl.com, t3.dh.lillecarl.com
#     A     37.27.129.237
#     AAAA  2a01:4f9:3071:11d7::2
#
# 443 on the public IPv4 is ./sni-proxy.nix's HAProxy. It passes these names
# to nginx on loopback with a PROXY v2 header, so nginx and dex's login limit
# see the client's address, and every other name still to nixlab3. IPv6
# reaches nginx directly.
{ config, ... }:
let
  ipv4 = "37.27.129.237";
  ipv6 = "2a01:4f9:3071:11d7::2";
  # ./sni-proxy.nix's backend `gate` dials this; the two must agree.
  haproxyPort = 8443;
  # The t3code user service in ./home.nix listens here.
  t3Port = 18789;
  gate = config.services.gate;
in
{
  sops.secrets = {
    gate-cookie-secret = { };
    dex-password-hash = { };
    dex-client-t3 = { };
  };

  services.gate = {
    enable = true;
    baseDomain = "dh.lillecarl.com";
    acmeEmail = "git@lillecarl.com";
    # ./dev-proxy.nix's token: DNS Edit on lillecarl.com.
    acme.credentialFiles.CLOUDFLARE_DNS_API_TOKEN_FILE = config.sops.secrets.cloudflare-dns-token.path;
    # 443 on every interface would open the tunnel proxy to every WireGuard
    # peer, not only the owner's (./wireguard.nix). The rules below open the
    # public addresses only.
    openFirewall = false;
    cookieSecretFile = config.sops.secrets.gate-cookie-secret.path;
    idp = {
      email = "git@lillecarl.com";
      username = "lillecarl";
      passwordHashFile = config.sops.secrets.dex-password-hash.path;
    };
    # T3 Code checks its own pairing token behind the gate too.
    apps.t3 = {
      upstream = "http://127.0.0.1:${toString t3Port}";
      clientSecretFile = config.sops.secrets.dex-client-t3.path;
      allowedEmails = [ gate.idp.email ];
    };
  };

  services.nginx = {
    defaultListen = [
      {
        addr = "[${ipv6}]";
        port = 443;
        ssl = true;
      }
      {
        addr = "127.0.0.1";
        port = haproxyPort;
        ssl = true;
        proxyProtocol = true;
      }
      {
        addr = ipv4;
        port = 80;
        ssl = false;
      }
      {
        addr = "[${ipv6}]";
        port = 80;
        ssl = false;
      }
    ];
    # Only a connection from loopback is HAProxy's, so only there does the
    # PROXY header name the client.
    commonHttpConfig = ''
      set_real_ip_from 127.0.0.1;
      real_ip_header proxy_protocol;
    '';
  };

  networking.firewall.extraCommands = ''
    iptables -A nixos-fw -d ${ipv4} -p tcp --dport 80 -j nixos-fw-accept
    ip6tables -A nixos-fw -d ${ipv6} -p tcp -m multiport --dports 80,443 -j nixos-fw-accept
  '';
}
