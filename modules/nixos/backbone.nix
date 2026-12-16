# eBGP between this machine's own hosts, over WireGuard tunnels the hosts
# define. Each host owns one IPv4 loopback /32 and announces only that. A
# transit host (hetztop) also passes on what one peer announced to the
# others, and forwards only loopback-to-loopback traffic between them. A
# leaf (the macbook) speaks no BGP: its host routes it statically and
# announces it.
#
# The tunnels set allowedIPsAsRoutes = false and list the far loopbacks in
# allowedIPs: WireGuard admits the packets, and BGP decides the routes.
{
  config,
  lib,
  pkgs,
  ...
}:
let
  cfg = config.croshome.backbone;
  inherit (lib) mkOption types;
  names = import ../backbone-hosts.nix;

  peerNames = lib.attrNames cfg.peers;
  leafRoutes = lib.mapAttrsToList (_: l: "${l.address}/32") cfg.leaves;
  # Peers and leaves alike: a tunnel interface and the /32s behind it.
  links =
    lib.mapAttrs (_: p: { inherit (p) interface accept; }) cfg.peers
    // lib.mapAttrs (_: l: {
      inherit (l) interface;
      accept = [ "${l.address}/32" ];
    }) cfg.leaves;
  linkNames = lib.attrNames links;
  othersOf = name: lib.filter (n: n != name) linkNames;
  announcedTo =
    name:
    lib.unique (
      [ "${cfg.loopback}/32" ]
      ++ leafRoutes
      ++ lib.optionals cfg.transit (lib.concatMap (n: links.${n}.accept) (othersOf name))
    );
  everything = lib.unique (
    [ "${cfg.loopback}/32" ] ++ lib.concatMap (l: l.accept) (lib.attrValues links)
  );

  prefixList =
    list: prefixes:
    lib.concatImapStrings (
      i: p: "ip prefix-list ${list} seq ${toString (i * 10)} permit ${p}\n"
    ) prefixes;

  policy = name: ''
    ${prefixList "bb-${name}-in" cfg.peers.${name}.accept}
    route-map bb-${name}-in permit 10
     match ip address prefix-list bb-${name}-in
    ${prefixList "bb-${name}-out" (announcedTo name)}
    route-map bb-${name}-out permit 10
     match ip address prefix-list bb-${name}-out
    !
  '';

  neighbour = name: ''
    ${" "}neighbor ${cfg.peers.${name}.address} remote-as ${toString cfg.peers.${name}.asn}
    ${" "}neighbor ${cfg.peers.${name}.address} description ${name}
  '';

  activate = name: ''
    ${"  "}neighbor ${cfg.peers.${name}.address} activate
    ${"  "}neighbor ${cfg.peers.${name}.address} route-map bb-${name}-in in
    ${"  "}neighbor ${cfg.peers.${name}.address} route-map bb-${name}-out out
  '';

  # One rule per (source, destination) pair: four loopbacks at most, so a
  # set would add a dependency for nothing.
  forwardRules = lib.concatMapStrings (
    from:
    lib.concatMapStrings (
      to:
      lib.concatMapStrings (
        src:
        lib.concatMapStrings (dst: ''
          iptables -w -A backbone-fwd -i ${links.${from}.interface} -o ${links.${to}.interface} -s ${src} -d ${dst} -j ACCEPT
        '') links.${to}.accept
      ) links.${from}.accept
    ) (othersOf from)
  ) linkNames;

  others = lib.filterAttrs (_: h: h.address != cfg.loopback) names.hosts;
in
{
  options.croshome.backbone = {
    enable = lib.mkEnableOption "eBGP between this machine's own hosts";

    asn = mkOption {
      type = types.ints.positive;
      description = "This host's AS number. On dynhetz it must equal the ASN its other `router bgp` blocks use: FRR runs one BGP instance.";
    };

    routerId = mkOption {
      type = types.nullOr types.str;
      default = null;
      description = "BGP router ID. Null leaves it to another module that already sets it.";
    };

    loopback = mkOption {
      type = types.str;
      example = "10.44.0.1";
      description = "This host's backbone address. It goes on `lo` as a /32, and it is the source address of routes learned over the backbone.";
    };

    transit = mkOption {
      type = types.bool;
      default = false;
      description = "Pass routes and loopback-to-loopback traffic between peers.";
    };

    peers = mkOption {
      default = { };
      description = "BGP neighbours, by host name.";
      type = types.attrsOf (
        types.submodule {
          options = {
            interface = mkOption {
              type = types.str;
              description = "The WireGuard interface that reaches this peer.";
            };
            address = mkOption {
              type = types.str;
              description = "The peer's tunnel address. The session runs to it.";
            };
            asn = mkOption {
              type = types.ints.positive;
              description = "The peer's AS number.";
            };
            accept = mkOption {
              type = types.listOf types.str;
              description = "The exact /32 prefixes this peer may announce. Everything else it sends is dropped.";
            };
          };
        }
      );
    };

    leaves = mkOption {
      default = { };
      description = "Hosts behind a tunnel that speak no BGP. Each gets a static route to its interface, and this host announces it.";
      type = types.attrsOf (
        types.submodule {
          options = {
            interface = mkOption {
              type = types.str;
              description = "The WireGuard interface that reaches this leaf.";
            };
            address = mkOption {
              type = types.str;
              description = "The leaf's backbone address, a /32.";
            };
          };
        }
      );
    };
  };

  config = lib.mkIf cfg.enable {
    # The other hosts by bare name and by `<host>.bb.internal`; this host only
    # by the latter, so its own name keeps resolving as before.
    networking.hosts = {
      ${cfg.loopback} = [ "${config.networking.hostName}.${names.domain}" ];
    }
    // lib.mapAttrs' (n: h: lib.nameValuePair h.address [ "${n}.${names.domain}" n ]) others;

    programs.ssh.knownHosts = lib.mapAttrs (n: h: {
      hostNames = [
        n
        "${n}.${names.domain}"
        h.address
      ];
      publicKey = h.hostKey;
    }) (lib.filterAttrs (_: h: h.hostKey != null) names.hosts);

    # networkd would take over `lo` for this and could drop 127.0.0.1 as
    # foreign, so there the address goes on a dummy device of its own.
    # Scripted networking's network-addresses-lo is wanted by network.target,
    # which a switch does not start new units for: measured on hetztop
    # 2026-12-11, the address came only with a reboot. multi-user.target's do.
    systemd.services.backbone-loopback = lib.mkIf (!config.networking.useNetworkd) {
      description = "Backbone loopback address";
      wantedBy = [ "multi-user.target" ];
      after = [ "network-pre.target" ];
      before = [ "frr.service" ];
      serviceConfig = {
        Type = "oneshot";
        RemainAfterExit = true;
        ExecStart = "${pkgs.iproute2}/bin/ip addr replace ${cfg.loopback}/32 dev lo";
        ExecStop = "${pkgs.iproute2}/bin/ip addr del ${cfg.loopback}/32 dev lo";
      };
    };
    systemd.network = lib.mkIf config.networking.useNetworkd {
      netdevs."40-bb0".netdevConfig = {
        Name = "bb0";
        Kind = "dummy";
      };
      networks."40-bb0" = {
        matchConfig.Name = "bb0";
        address = [ "${cfg.loopback}/32" ];
        linkConfig.RequiredForOnline = "no";
      };
    };

    services.frr.bgpd.enable = true;
    services.frr.config = lib.mkAfter ''
      ${lib.concatMapStrings policy peerNames}
      ! Without a source, a reply to a far loopback leaves from the tunnel
      ! address, which no peer has a route back to.
      ${prefixList "bb-all" everything}
      route-map bb-src permit 10
       match ip address prefix-list bb-all
       set src ${cfg.loopback}
      route-map bb-src permit 20
      ip protocol bgp route-map bb-src
      ${lib.optionalString (cfg.leaves != { }) "ip protocol static route-map bb-src"}
      ${lib.concatMapStrings (l: ''
        ip route ${l.address}/32 ${l.interface}
      '') (lib.attrValues cfg.leaves)}
      !
      router bgp ${toString cfg.asn}
      ${
        lib.optionalString (cfg.routerId != null) " bgp router-id ${cfg.routerId}\n"
      } bgp log-neighbor-changes
       no bgp default ipv4-unicast
      ${lib.concatMapStrings neighbour peerNames}
       address-family ipv4 unicast
        network ${cfg.loopback}/32
      ${lib.concatMapStrings (r: "  network ${r}\n") leafRoutes}
      ${lib.concatMapStrings activate peerNames}
       exit-address-family
      !
    '';

    networking.firewall.interfaces = lib.mapAttrs' (
      _: p: lib.nameValuePair p.interface { allowedTCPPorts = [ 179 ]; }
    ) cfg.peers;

    # IPv4 forwarding is a flag on the receiving interface. Setting it on the
    # tunnels alone leaves every other interface of a transit host as it was.
    networking.wireguard.interfaces = lib.mkIf cfg.transit (
      lib.mapAttrs' (
        _: p:
        lib.nameValuePair p.interface {
          postSetup = "echo 1 > /proc/sys/net/ipv4/conf/${p.interface}/forwarding";
        }
      ) links
    );

    networking.firewall.extraCommands = lib.mkIf cfg.transit ''
      iptables -w -N backbone-fwd 2>/dev/null || iptables -w -F backbone-fwd
      iptables -w -D FORWARD -j backbone-fwd 2>/dev/null || true
      iptables -w -I FORWARD -j backbone-fwd
      ${forwardRules}
      ${lib.concatMapStrings (p: ''
        iptables -w -A backbone-fwd -i ${p.interface} -j DROP
        iptables -w -A backbone-fwd -o ${p.interface} -j DROP
      '') (lib.attrValues links)}
    '';
    networking.firewall.extraStopCommands = lib.mkIf cfg.transit ''
      iptables -w -D FORWARD -j backbone-fwd 2>/dev/null || true
      iptables -w -F backbone-fwd 2>/dev/null || true
      iptables -w -X backbone-fwd 2>/dev/null || true
    '';
  };
}
