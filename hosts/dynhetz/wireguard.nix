# General-purpose access to dynhetz itself -- not scoped to any particular
# service: this gets each peer (lillecarl's MacBook, and a MikroTik router
# set up as an exit node) a real address dynhetz will route to, for
# whatever dynhetz ends up hosting.
#
# IPv6 is the point, alongside the private IPv4 range every VPN like this
# needs anyway: Hetzner routes dynhetz's whole /64
# (2a01:4f9:3071:11d7::/64) to its link-local gateway (see
# ../default.nix's systemd.network.networks."10-eth0" and its own
# comment) rather than treating it as a shared segment needing NDP proxy
# -- confirmed against Hetzner's own docs, not assumed, since getting
# this wrong would mean traffic for the carved-out range silently never
# arrives. That means a sub-range of it can just be assigned to another
# local interface and routed normally, no proxy-ndp/ndppd needed: giving
# wg-dynhetz 2a01:4f9:3071:11d7:90::1/112 makes the kernel's own
# more-specific connected route carry anything for that /112 there
# automatically, on top of the /64 that already arrives at dynhetz
# unconditionally. Once a peer has a real address in that block, it can
# reach any service dynhetz binds anywhere in the /64 directly -- same
# machine, different interface, no forwarding or NAT involved, since the
# traffic terminates on dynhetz itself rather than passing through it.
#
# Peers deliberately do NOT get a pushed default route (0.0.0.0/0 /
# ::/0) -- only 10.100.0.0/24 and the /64 are routed through the tunnel,
# so this only ever carries traffic to dynhetz itself, never general
# internet traffic. The MikroTik is the exception: as an exit node its
# own script routes everything in, and its server-side allowed-ips is
# 0.0.0.0/0,::/0 to accept those sources. Until this host forwards and
# NATs that traffic (not yet), such packets go nowhere.
#
# Sub-range allocation within the /64, so future networks don't collide
# with this one by accident: each network gets its own /80, chosen by
# the fifth hextet (the first 16 bits after the routed /64).
#
#   2a01:4f9:3071:11d7:0090::/80  -- wg-dynhetz (this file). Only the
#                                    /112 at ::90:: is actually in use.
#   2a01:4f9:3071:11d7:00a0::/76  -- free. SG1 numbered here until it
#                                    moved to its own floating /64 on
#                                    sg1-router (solid-kubernetes
#                                    environments/sg1/ipv6.nix).
#   2a01:4f9:3071:11d7:00b0::/80  -- pods of the single-node Kubernetes
#                                    cluster on this host, on cni0. In
#                                    use: ../dynhetz/kubernetes. That
#                                    cluster's Services are ULA
#                                    (fd00:10:96::/108) and take nothing
#                                    from here, because a ClusterIP never
#                                    leaves the node.
#   2a01:4f9:3071:11d7:00c0::/80  -- virtual machines run by KubeVirt in that
#                                    cluster, on the talos0 bridge. In use:
#                                    ../dynhetz/kubernetes/vm-network.nix. A
#                                    Talos node's address is chosen by whoever
#                                    declares it, because its API certificate
#                                    names its own address and is written
#                                    before the node exists. Other machines
#                                    get one from DHCPv6 out of ::1:0/112.
#   2a01:4f9:3071:11d7:00d0::/80  -- free. It held the pods of the guest
#                                    cluster nixlab2, which is gone. Reuse it
#                                    before taking a new one.
#   2a01:4f9:3071:11d7:00d1::/80  -- pods of the guest cluster nixlab3
#                                    (solid-kubernetes). Its nodes announce
#                                    their /96 sub-prefixes over BGP:
#                                    ./kubernetes/guest-routing.nix.
#   2a01:4f9:3071:11d7:00e0::/80  -- free. It held the OpenVPN udp/1194
#                                    client pool; OpenVPN is gone (2026-10).
#                                    Reuse it before taking a new one.
#   2a01:4f9:3071:11d7:00e1::/80  -- free. It held the OpenVPN tcp/443
#                                    client pool; same removal. Reuse it
#                                    before taking a new one.
#   2a01:4f9:3071:11d7:00e2::/80  -- LoadBalancer services for the nixlab3
#                                    guest cluster. Only the first /112 out of
#                                    it is committed:
#                                    2a01:4f9:3071:11d7:e2::/112. The rest of
#                                    the /80 is free. Like every prefix here,
#                                    the range is unreachable until something
#                                    owns or announces it -- handing the guest
#                                    agent this /112 does not route it.
#
# Guest pods are global addresses out of this table rather than ULA, for the
# same reason the host cluster's are: a pod's source address should be real on
# the way out. The space is not the constraint people assume -- the fifth
# hextet names the /80, so there are 65536 of them, and 4096 even at the
# every-sixteenth spacing this table uses. One per guest cluster costs nothing.
#
# A global prefix here is only half the job. `2a01:4f9:3071:11d7::/64` is a
# connected route on eth0, so an address in it with no more-specific route is
# treated as on-link: the kernel sends a neighbour solicitation onto eth0,
# nothing answers, and the packet is dropped. That applies to the return half
# of an outbound connection too, so a guest pod prefix with no route is not
# "reachable only outbound", it is not reachable at all. Every /80 above works
# because something owns it on a local interface. A guest cluster's pods sit
# behind ../dynhetz/kubernetes/vm-network.nix's bridge instead, one sub-prefix
# per node, so they need a route per node -- which is what a routing daemon on
# this host is for, and there is not one yet.
#
# ../dynhetz/nat64.nix takes nothing from this table. It translates into
# 64:ff9b::/96, which RFC 6052 reserves globally for exactly that, and Jool
# hooks PREROUTING rather than owning an interface -- so there is no device
# here wanting an address of its own.
#
#   2a01:4f9:3071:11d7:00e3::/80  -- one WireGuard peer per user account, in
#                                    use: this file. A whole /80 rather than a
#                                    /112 out of ::90:: on purpose: addresses
#                                    here are chosen by hashing the username,
#                                    and 48 bits of host space makes a
#                                    collision between nine users about 1 in
#                                    7e12. The ::90::/112 above stays for the
#                                    two hand-declared peers.
#
# The next network takes ::00e4::/80 (::00e2::/80's first /112 is taken
# above, its remainder is free).
#
# Not a systemd.network.netdevs entry: WireGuardPeer's PublicKey has no
# file-based option in systemd's own netdev format (unlike
# PrivateKeyFile/PresharedKeyFile), so it would have to be a literal value
# baked into this file at Nix eval time -- meaning either committing key
# material to the repo, or a separate script writing back into the
# checkout, neither of which fits "generated once, locally, kept out of
# the repo". Configuring the interface imperatively via `wg set`, entirely
# at activation time, sidesteps that.
{ pkgs, lib, ... }:
let
  # Remote access to the lab per the wiki (kunskapsbank/guider/SBG1-serverall.md,
  # "remote access"): not every dynusers account gets a peer, only these. Keep
  # in sync with that page -- a name here without a dynusers directory breaks
  # the home-directory install below.
  wgUsers = [
    "dparm"
    "hholm"
    "jsjoh"
    "rholm"
    "taron"
  ]
  ++ [ "lillecarl" ];

  # Extra devices of one account, each a peer of its own: its own key, its
  # own address from the hash of `name`, so it can be connected at the
  # same time as the account's own profiles. Its files land in the
  # owner's home as wg-<device>-*.conf: the Android app names a tunnel
  # after the file and refuses a name longer than 15 characters, and
  # wg-dynhetz-phone-dual is 21.
  wgDevices = [
    {
      name = "lillecarl-phone";
      owner = "lillecarl";
      device = "phone";
    }
    {
      name = "lillecarl-shitbox";
      owner = "lillecarl";
      device = "shitbox";
    }
    # Its own key, so the always-on -int tunnel runs beside any account
    # profile.
    {
      name = "lillecarl-macbook";
      owner = "lillecarl";
      device = "macbook";
    }
    # The office meeting kiosk (Dynamist's, ~/Code/meetinghub), so agents
    # reach it over ssh from here when it is away from the LAN. Not trusted:
    # it runs a browser and gives that user root, so it gets no owner access
    # to this host's ports.
    {
      name = "meetinghub";
      owner = "lillecarl";
      device = "meetinghub";
      trusted = false;
    }
  ];

  # Every peer: name (hashed into its addresses), owner (whose home gets
  # the files), the file prefix, and whether the owner's access applies.
  wgPeers =
    map (user: {
      name = user;
      owner = user;
      prefix = "wg-dynhetz";
      trusted = true;
    }) wgUsers
    ++ map (d: {
      inherit (d) name owner;
      prefix = "wg-${d.device}";
      trusted = d.trusted or true;
    }) wgDevices;

  # WireGuard has no address assignment. A peer's address is written into its
  # own config and repeated in the server's allowed-ips, and the two must
  # agree forever -- so the address has to be a pure function of something
  # stable. The username is the only such thing here.
  #
  # Hashing it, rather than indexing a sorted list, is what makes removing an
  # account safe: an index shifts every account after the removed one onto a
  # different address, silently invalidating configs already in homes and
  # pointing allowed-ips at the wrong person. A hash moves nobody.
  #
  # The salt is a literal purpose string, so the same username in a future
  # network gets different addresses.
  hashOf = user: builtins.hashString "sha256" ("wg-dynhetz:" + user);

  # 16 bits for v4, which is the starved family: 10.101.0.0/16 leaves .0.0 and
  # .255.255 alone and reserves .0.1 for this host, so the hash maps onto
  # 2..65534.
  v4Num = user: 2 + lib.mod (lib.fromHexString (builtins.substring 0 4 (hashOf user))) 65533;
  userV4 = user: "10.101.${toString (v4Num user / 256)}.${toString (lib.mod (v4Num user) 256)}";

  # 48 bits for v6, the whole host part of the /80. Three hextets straight out
  # of the hash; no reduction, so nothing to get wrong.
  userV6 =
    user:
    let
      h = hashOf user;
    in
    "2a01:4f9:3071:11d7:e3:${builtins.substring 4 4 h}:${builtins.substring 8 4 h}:${builtins.substring 12 4 h}";

  # A hash can collide, and a collision here hands two people one address and
  # breaks both. 1 in 1800 for v4 at this headcount, far less for v6 -- rare
  # enough to never see and not rare enough to ignore, so it fails the build
  # instead. The fix if it ever fires is to change the salt above.
  noCollision =
    family: f:
    let
      addrs = map (p: f p.name) wgPeers;
      dupes = lib.subtractLists (lib.unique addrs) addrs;
    in
    lib.assertMsg (dupes == [ ]) (
      "hosts/dynhetz/wireguard.nix: ${family} hash collision on ${toString dupes}. "
      + "Change the salt in `hashOf`."
    );

  # sg1's out-of-band network behind oobtik: VLAN 99 holds the nodes' eno1,
  # the BMCs, sg1-wgt's management and the switches' management (.1-.3).
  # wg-dynhetz sits in oobtik's VRF oob, whose only other route leads to
  # sg1-router, so nothing else is reachable this way. The fabric, the API
  # VIP and the pods come over wg-sg1-n9 by BGP (./sg1-uplink.nix).
  # 10.247.98.0/28: the GX10s' oob0, which 10gtik routes into VLAN 99
  # (solid-kubernetes environments/sg1/oob.nix, RFC-021 P14).
  oobtikNets = [
    "10.247.99.0/24"
    "10.247.98.0/28"
  ];

  # Peers of the account that owns this machine reach every port on it, so a
  # service in development binds to the tunnel address and the phone opens it.
  # Matching on the source address is safe: WireGuard drops a packet whose
  # source is not in its sender's allowed-ips, and each address below is a
  # /32 or /128 held by one peer. The MikroTik's 0.0.0.0/0 cannot claim it,
  # because a longer prefix wins.
  hostOwner = "lillecarl";
  isOwn = p: p.owner == hostOwner && p.trusted;
  ownPeers = lib.filter isOwn wgPeers;

  peerLines = lib.concatMapStrings (p: ''
    wg_user_peer ${p.name} ${userV4 p.name} ${userV6 p.name} ${p.owner} ${p.prefix} ${
      if isOwn p then "own" else "other"
    }
  '') wgPeers;
  ownPeerRules = lib.concatMapStrings (p: ''
    iptables -w -A nixos-fw -i wg-dynhetz -s ${userV4 p.name} -j nixos-fw-accept
    ip6tables -w -A nixos-fw -i wg-dynhetz -s ${userV6 p.name} -j nixos-fw-accept
  '') ownPeers;
in
assert noCollision "IPv4" userV4;
assert noCollision "IPv6" userV6;
{
  # staticd installs these whenever wg-dynhetz is up, and again after the link
  # is recreated. From the start script they failed while the link was down.
  services.frr.config = lib.mkAfter ''
    !
    ${lib.concatMapStrings (net: ''
      ip route ${net} wg-dynhetz
    '') oobtikNets}
    !
  '';

  systemd.services.wireguard-dynhetz = {
    description = "Bring up the dynhetz WireGuard interface (general access)";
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
    script = ''
      set -euo pipefail
      dir=/var/lib/wireguard-dynhetz
      install -d -m 0700 "$dir"
      cd "$dir"

      umask 077
      if [ ! -f server.key ]; then
        wg genkey > server.key
        wg pubkey < server.key > server.pub
      fi
      # Three peers, each with its own keypair and its own `wg set ... peer`
      # line -- WireGuard has no equivalent of a certificate CN multiple
      # peers can share. client.* is lillecarl's MacBook, generated once
      # with its whole client config handed out. mikrotik.* is the
      # MikroTik router: an exit-node client, so it may send from any
      # address. oobtik.* is a second MikroTik, reachable from here. It
      # holds its own two addresses and the networks behind it. WireGuard
      # picks the peer by longest prefix, so these win over mikrotik's
      # 0.0.0.0/0,::/0; oobtik itself cannot also hold a default.
      if [ ! -f client.key ]; then
        wg genkey > client.key
        wg pubkey < client.key > client.pub
      fi
      if [ ! -f mikrotik.key ]; then
        wg genkey > mikrotik.key
        wg pubkey < mikrotik.key > mikrotik.pub
      fi
      if [ ! -f oobtik.key ]; then
        wg genkey > oobtik.key
        wg pubkey < oobtik.key > oobtik.pub
      fi

      ip link show wg-dynhetz >/dev/null 2>&1 || ip link add wg-dynhetz type wireguard
      wg set wg-dynhetz \
        private-key server.key \
        listen-port 51820 \
        peer "$(cat client.pub)" \
        allowed-ips 10.100.0.2/32,2a01:4f9:3071:11d7:90::2/128 \
        peer "$(cat mikrotik.pub)" \
        allowed-ips 0.0.0.0/0,::/0 \
        peer "$(cat oobtik.pub)" \
        allowed-ips 10.100.0.4/32,2a01:4f9:3071:11d7:90::4/128,${lib.concatStringsSep "," oobtikNets}

      ip addr replace 10.100.0.1/24 dev wg-dynhetz
      ip -6 addr replace 2a01:4f9:3071:11d7:90::1/112 dev wg-dynhetz

      # The per-user network. Both addresses are on the same interface, so the
      # kernel's connected routes carry each range without anything further.
      ip addr replace 10.101.0.1/16 dev wg-dynhetz
      ip -6 addr replace 2a01:4f9:3071:11d7:e3::1/80 dev wg-dynhetz

      ip link set wg-dynhetz up

      # One peer per account. The addresses come from ../wireguard.nix's hash
      # of the username, computed at eval time, so the allowed-ips here and
      # the Address in the user's own file cannot drift: both are printed from
      # the same Nix expression.
      #
      # A user's key is theirs alone. A WireGuard config is the whole
      # credential, so each file is 0600 and owned by its user, and nobody
      # else's file is readable.
      install -d -m 0700 users

      wg_user_peer() {
        local user="$1" v4="$2" v6="$3" owner="$4" prefix="$5" own="$6"

        if [ ! -f "users/$user.key" ]; then
          wg genkey > "users/$user.key"
          wg pubkey < "users/$user.key" > "users/$user.pub"
        fi

        wg set wg-dynhetz \
          peer "$(cat "users/$user.pub")" \
          allowed-ips "$v4/32,$v6/128"

        # Rewritten every activation, like client.conf above: self-heals if
        # deleted, and picks up a changed endpoint or address without anyone
        # having to notice the old file was stale.
        # DNS is not optional here, and the reason is macOS-specific.
        #
        # macOS sends AAAA queries only when `scutil --nwi` reports IPv6
        # reachable, and that is decided by network SERVICES, not
        # interfaces. A tun interface with a global address and working
        # connectivity does not count: every resolver is then flagged
        # "Request A records", and getaddrinfo stops returning AAAA for
        # any name at all.
        #
        # This line only does its job with a client that registers a real
        # network service. Measured: with WireGuard.app (NetworkExtension) the
        # interface reports flags 0x7 (IPv4,IPv6,DNS), nwi goes Reachable, ten
        # resolvers flip to "Request AAAA records" and this resolver applies.
        # With wg-quick it will not, for the same reason OpenVPN Connect
        # cannot -- so hand users the app, not the CLI.
        #
        # 64:ff9b::/96 rides along because that resolver does DNS64: a name
        # with no AAAA is answered with a synthesized address in that prefix,
        # and Jool on dynhetz translates it. Without the route those answers
        # point nowhere, and this tunnel pushes no default route to cover
        # the prefix by accident, so the route is stated explicitly.
        # Two files, one keypair. They differ only in AllowedIPs, which on the
        # client side is a routing table and nothing else -- the server's
        # allowed-ips for this peer stays the pair of host addresses either
        # way, because the peer still only ever sends from its own address.
        # So no server-side change distinguishes them, and a user can switch
        # by activating the other tunnel.
        #
        # They share a key deliberately: two keys would mean two peers and two
        # addresses for one person, and the hash gives one address per
        # account. The cost is that running both at once is not allowed --
        # same key and same address on two interfaces makes the server's
        # endpoint flap between them. The header comment in each file says so.
        # dnsline is a whole line or empty, not an address, because a profile
        # that does not route 64:ff9b::/96 must not point at a DNS64
        # resolver: it would answer every IPv4-only name with a synthesized
        # address the tunnel cannot carry, which is worse than not answering
        # at all. Empty leaves a blank line, which an INI section does not
        # mind.
        wg_user_conf() {
          local name="$1" addr="$2" allowed="$3" dnsline="$4" note="$5"
          # `cat -s` because an empty dnsline leaves its own blank line next
          # to the section separator, and two in a row reads like a mistake
          # in a file people open by hand.
          cat <<USERCONF | cat -s > "users/$user$name.conf"
      # $note
      #
      # Generated on dynhetz for $user. Do not run this at the same time as
      # another wg-dynhetz profile: they carry the same key and address, and
      # the server will flap between whichever spoke last.
      [Interface]
      PrivateKey = $(cat "users/$user.key")
      Address = $addr
      $dnsline

      [Peer]
      PublicKey = $(cat server.pub)
      Endpoint = 37.27.129.237:51820
      AllowedIPs = $allowed
      PersistentKeepalive = 25
      USERCONF
          chmod 600 "users/$user$name.conf"
        }

        # Two profiles, split by address family rather than by scope.
        #
        # IPv6-only carries no IPv4 anywhere -- not in Address, not in
        # AllowedIPs -- and deliberately does NOT carry ::/0. Both halves of
        # that are measured, and the second cost two attempts.
        #
        # Attempt one was ::/0 with no 0.0.0.0/0. Every IPv4 destination
        # blackholed: ping to 1.1.1.1 and 8.8.8.8 silent, curl -4 timing out
        # at 12s. The theory was that the client synthesised an IPv4 default
        # into the tunnel with nowhere to send it.
        #
        # Attempt two dropped the v4 address as well, on the theory that an
        # interface with no v4 settings gives the app nothing to build a v4
        # route from. That half was right -- nwi reported `flags 0x6
        # (IPv6,DNS)`, no IPv4 flag, and no utun default appeared. IPv4 died
        # anyway, by a different mechanism: routing ::/0 makes the tunnel the
        # primary service, macOS demotes en0, and its IPv4 default comes back
        # IFSCOPE'd (`default 10.240.31.170 UGScIg en0`). An interface-scoped
        # default is not a global one, so `route -n get -inet 1.1.1.1` answers
        # "not in table" and connects fail instantly with Network
        # unreachable. A primary service with no IPv4 leaves the host with no
        # usable IPv4 default anywhere.
        #
        # Attempt three dropped ::/0 as well, to stop the tunnel becoming
        # primary. IPv4 came back clean -- `default 10.240.31.170 UGScg en0`,
        # no capital I, and route -n get returning en0 -- and IPv6 vanished
        # from nwi entirely, with the global address plainly still on the
        # interface. That is the finding that decides the whole design:
        #
        #   macOS reports IPv6 in nwi only when the tunnel is the primary
        #   IPv6 service, which takes a DEFAULT ROUTE. A global address on
        #   the interface is not enough.
        #
        # And nwi reporting IPv6 is what makes getaddrinfo ask for AAAA, so
        # without it Safari cannot resolve a lab name -- the exact fault this
        # all started from. Four shapes, one client, one night:
        #
        #   AllowedIPs                v4 addr | nwi IPv6 | IPv4 on macOS
        #   ::/0, 10.101.0.0/16         yes   | present  | dead, blackholed
        #   ::/0                         no   | present  | dead, en0 IFSCOPE'd
        #   lab prefixes, no ::/0       yes   | ABSENT   | works
        #   0.0.0.0/0, ::/0             yes   | present  | works (UNTESTED)
        #
        # The two requirements meet in exactly one place on a Mac: carry ::/0
        # so nwi sees IPv6, and carry 0.0.0.0/0 so the IPv4 that demotion
        # takes away has somewhere to go. That is the dual profile below.
        #
        # This profile keeps ::/0 and no IPv4 because that is what "IPv6
        # only" means, and it is correct on Linux and Android, where none of
        # the nwi or IFSCOPE machinery exists. On macOS it costs IPv4, and
        # the file says so in its own header rather than leaving someone to
        # find out.
        wg_user_conf "-v6" \
          "$v6/80" \
          "::/0" \
          "DNS = 2a01:4f9:3071:11d7::2" \
          "IPv6 only -- all IPv6 egresses from dynhetz, no IPv4 anywhere. ON macOS THIS COSTS YOU IPv4: routing ::/0 makes this the primary service and macOS scopes away the Wi-Fi IPv4 default, leaving none usable. Use wg-dynhetz-dual.conf on a Mac. Correct on Linux and Android."

        # The smallest profile: our /64 and nothing else. No IPv4 address, no
        # IPv4 route, no default route in either family, and no DNS.
        #
        # It is row three of the table above, so its one limitation is known
        # rather than waiting to be found: with no default route the tunnel
        # never becomes the primary IPv6 service, macOS does not report IPv6
        # in nwi, and getaddrinfo therefore does not ask for AAAA. Safari and
        # anything else going through getaddrinfo will not resolve a lab name
        # on a Mac. Tools that ask for AAAA themselves -- curl -6, dig,
        # ping6 -- work fine, and so does everything on Linux, where none of
        # that machinery exists.
        #
        # No DNS line on purpose. The lab names are in public DNS (verified
        # against Cloudflare and Google), so the system resolver already
        # answers them correctly, and pointing at the DNS64 resolver without
        # routing 64:ff9b::/96 would break every IPv4-only name instead of
        # helping.
        #
        # What it buys over the other two is blast radius: it touches exactly
        # one prefix and leaves every other route on the machine alone.
        wg_user_conf "-lab" \
          "$v6/80" \
          "2a01:4f9:3071:11d7::/64" \
          "" \
          "Lab only, IPv6 only. Routes our /64 and nothing else -- no IPv4 anywhere, no default route, your normal traffic untouched. On macOS, Safari will NOT resolve lab names on this profile (no default route means macOS reports no IPv6, so getaddrinfo skips AAAA); curl -6, dig and ping6 work, as does everything on Linux."

        # Both defaults, and 0.0.0.0/0 is load-bearing rather than tidy.
        #
        # Measured on macOS with WireGuard.app: the app installs an IPv4
        # default route into the tunnel as soon as ::/0 makes this a full
        # tunnel, whether or not AllowedIPs asks for one. With v4 captured and
        # nowhere to go, every v4 destination blackholed -- ping to 1.1.1.1
        # and 8.8.8.8 silent, curl -4 timing out at 12s. Naming 0.0.0.0/0
        # gives that capture somewhere to land instead of pretending it is not
        # happening. ::/0 and 0.0.0.0/0 subsume the lab /64, 64:ff9b::/96 and
        # 10.101.0.0/16, so none are repeated.
        #
        # dynhetz NATs the v4 half, and has since the MikroTik exit node:
        # nixos-nat-pre marks by interface, nixos-filter-forward accepts
        # wg-dynhetz -> eth0, nixos-nat-post MASQUERADEs mark 1 out eth0. All
        # three are interface-based, so the per-user /16 was covered the
        # moment it appeared on wg-dynhetz. The v6 half needs no NAT at all --
        # each peer's address is globally routable out of the /64.
        #
        # The cost is real and belongs in the file: everything now leaves from
        # a Hetzner datacenter address, so expect CAPTCHAs, geolocation
        # errors and the occasional rate-limit on consumer services. The
        # IPv6-only profile above avoids that for IPv4 by leaving IPv4 alone.
        wg_user_conf "-dual" \
          "$v4/16, $v6/80" \
          "0.0.0.0/0, ::/0" \
          "DNS = 2a01:4f9:3071:11d7::2" \
          "Dual stack. ALL your traffic egresses from dynhetz -- IPv6 with your own global address, IPv4 NATed out of this host. Expect CAPTCHAs and wrong geolocation, since you appear to be in a Hetzner datacenter."

        # The lab profile plus DNS from ./dev-proxy.nix, which answers
        # *.dynhetz.internal and passes every other name on without DNS64.
        # Only the owner's peers get it: the firewall lets only them reach
        # the proxy behind those names.
        if [ "$own" = own ]; then
          wg_user_conf "-dev" \
            "$v6/80" \
            "2a01:4f9:3071:11d7::/64" \
            "DNS = 2a01:4f9:3071:11d7:e3::1" \
            "Lab only, IPv6 only, plus *.dynhetz.internal: <port>.dynhetz.internal opens 127.0.0.1:<port> on dynhetz. Every DNS query goes to dynhetz while this is up; your other traffic stays off the tunnel."

          # Always-on: dynhetz's own ranges in both families, no default
          # route and no DNS line. IPv4 because without a default route macOS
          # asks for A records only (row three above). The client resolves
          # the proxy's names itself, at 10.101.0.1 (../macbook/default.nix).
          wg_user_conf "-int" \
            "$v4/16, $v6/80" \
            "10.100.0.0/24, 10.101.0.0/16, 2a01:4f9:3071:11d7::/64" \
            "" \
            "dynhetz's own addresses only, both families. No default route and no DNS: safe to leave on. Resolve dynhetz.lillecarl.com and dynhetz.internal at 10.101.0.1 yourself (macOS: /etc/resolver)."
        fi

        # install(1) rather than a tmpfiles `C` rule: `C` copies only when the
        # destination does not exist, so a rule cannot refresh a file a user
        # already has.
        # Guarded on both sides: a listed account may have no system user yet,
        # or no home. Neither is worth failing the unit for -- an unconfigured
        # peer is harmless, a wg-dynhetz that never comes up is not, and this
        # runs before the MikroTik peer would be restored on a later boot.
        if id -u "$owner" >/dev/null 2>&1 && [ -d "/home/$owner" ]; then
          install -o "$owner" -g users -m 0600 \
            "users/$user-lab.conf" "/home/$owner/$prefix-lab.conf" || true
          install -o "$owner" -g users -m 0600 \
            "users/$user-v6.conf" "/home/$owner/$prefix-v6.conf" || true
          install -o "$owner" -g users -m 0600 \
            "users/$user-dual.conf" "/home/$owner/$prefix-dual.conf" || true
          if [ "$own" = own ]; then
            install -o "$owner" -g users -m 0600 \
              "users/$user-dev.conf" "/home/$owner/$prefix-dev.conf" || true
            install -o "$owner" -g users -m 0600 \
              "users/$user-int.conf" "/home/$owner/$prefix-int.conf" || true
          fi

          # The previous names, removed rather than left to rot. wg-dynhetz.conf
          # was lab-only and wg-dynhetz-full.conf blackholed IPv4; leaving
          # either in a home means somebody imports it next month and hits a
          # fault we already fixed.
          rm -f "/home/$owner/wg-dynhetz.conf" "/home/$owner/wg-dynhetz-full.conf"
        fi
      }

      ${peerLines}
      # An account that no longer exists keeps neither a peer nor a key. `wg
      # set` is incremental and never removes, so stale peers would otherwise
      # accumulate and keep working forever.
      for keyfile in users/*.key; do
        [ -e "$keyfile" ] || continue
        stale="$(basename "$keyfile" .key)"
        # Every peer, devices included: a list of accounts alone deletes a
        # device's key on the activation that created it.
        case " ${lib.concatStringsSep " " (map (p: p.name) wgPeers)} " in
          *" $stale "*) continue ;;
        esac
        wg set wg-dynhetz peer "$(cat "users/$stale.pub")" remove || true
        rm -f "users/$stale.key" "users/$stale.pub" \
              "users/$stale-lab.conf" "users/$stale-v6.conf" \
              "users/$stale-dual.conf" "users/$stale-dev.conf" \
              "users/$stale-int.conf" \
              "users/$stale.conf" "users/$stale-full.conf"
      done

      # A ready-to-import wg-quick config -- reassembled every run
      # (cheap), even once the keys themselves are already in place, so
      # it self-heals if it's ever deleted without the keys being
      # touched.
      cat <<EOF > client.conf
      [Interface]
      PrivateKey = $(cat client.key)
      Address = 10.100.0.2/24, 2a01:4f9:3071:11d7:90::2/112

      [Peer]
      PublicKey = $(cat server.pub)
      Endpoint = 37.27.129.237:51820
      AllowedIPs = 10.100.0.0/24, 2a01:4f9:3071:11d7::/64
      PersistentKeepalive = 25
      EOF
      chmod 600 client.conf

      # The MikroTik side as a paste-ready RouterOS 7 script, keys
      # embedded. The default-route lines stay commented: they switch
      # the LAN's internet traffic over, which is pointless until this
      # host NATs it out.
      cat <<EOF > mikrotik.rsc
      /interface/wireguard
      add name=wg-dynhetz mtu=1420 private-key="$(cat mikrotik.key)"
      /interface/wireguard/peers
      add interface=wg-dynhetz name=dynhetz \
          public-key="$(cat server.pub)" \
          endpoint-address=37.27.129.237 endpoint-port=51820 \
          allowed-address=0.0.0.0/0,::/0 persistent-keepalive=25s
      /ip/address
      add interface=wg-dynhetz address=10.100.0.3/24
      /ipv6/address
      add interface=wg-dynhetz address=2a01:4f9:3071:11d7:90::3/112
      # exit-node switch -- the server side (NAT, forwarding) is in
      # place; these two lines route the LAN's internet out through it:
      # /ip/route add dst-address=0.0.0.0/0 gateway=wg-dynhetz
      # /ipv6/route add dst-address=::/0 gateway=wg-dynhetz
      EOF
      chmod 600 mikrotik.rsc

      # oobtik routes dynhetz's IPv4 networks into the tunnel, and all IPv6:
      # dynhetz is the SG1 lab's IPv6 uplink (operator decision 2026-10-20),
      # so the peer allows ::/0 and oobtik's IPv6 default points here. Its
      # LAN can still leave through dynhetz behind a masquerade onto
      # wg-dynhetz, because the server accepts only oobtik's own addresses.
      cat <<EOF > oobtik.rsc
      /interface/wireguard
      add name=wg-dynhetz mtu=1420 private-key="$(cat oobtik.key)"
      /interface/wireguard/peers
      add interface=wg-dynhetz name=dynhetz \
          public-key="$(cat server.pub)" \
          endpoint-address=37.27.129.237 endpoint-port=51820 \
          allowed-address=10.100.0.0/24,::/0 \
          persistent-keepalive=25s
      /ip/address
      add interface=wg-dynhetz address=10.100.0.4/24
      /ipv6/address
      add interface=wg-dynhetz address=2a01:4f9:3071:11d7:90::4/112
      EOF
      chmod 600 oobtik.rsc
    '';
  };

  networking.firewall.allowedUDPPorts = [ 51820 ];

  # The resolver the per-user configs point at listens on the node address,
  # and a peer's query arrives on this interface. Nothing else opens 53 here:
  # ../nat64.nix's own comment says the unbound access-control and the
  # firewall "are both needed, and either one alone fails quietly", and this
  # is what that looks like from the client -- ICMP answers, DNS times out,
  # and the timeout reads as an unlisted source rather than a dropped packet.
  #
  # Scoped to this interface rather than adding wg-dynhetz to
  # trustedInterfaces. Every packet here is an authenticated peer, but the
  # MikroTik peer holds allowed-ips 0.0.0.0/0, so trusting the interface
  # would also expose this host's every port to whatever that router
  # forwards. One port is the smaller statement.
  networking.firewall.interfaces."wg-dynhetz" = {
    allowedUDPPorts = [ 53 ];
    allowedTCPPorts = [ 53 ];
  };

  # Two things now rely on this, not one: the MikroTik exit node, and any
  # user on the -full profile above, whose IPv4 default also lands here. The
  # rules are interface-based rather than prefix-based, so the per-user
  # 10.101.0.0/16 was covered the moment it appeared on wg-dynhetz -- do not
  # narrow them to the /24 on the assumption that the MikroTik is the only
  # client.
  #
  # networking.nat does the IPv4 half
  # -- MASQUERADE out eth0 for traffic arriving on wg-dynhetz, the
  # matching FORWARD accept, and the forwarding sysctls. The firewall
  # backend here is iptables (see ../libvirt-lab-net.nix), so this chain
  # work is real and not a filterForward no-op.
  #
  # IPv6 does not NAT: the peer's address 2a01:4f9:3071:11d7:90::3 is a
  # real global address out of the routed /64 (see the allocation table
  # above), so forwarded packets leave with their own source and
  # replies ride the /64's connected route back. networking.nat with
  # enableIPv6 off adds no IPv6 rules at all, so the FORWARD accepts
  # come from extraCommands -- trustedInterfaces is INPUT-only on the
  # iptables backend and opens no forwarding.
  #
  # The MSS clamps cover LAN clients behind the MikroTik: they speak
  # 1500-byte Ethernet, the tunnel carries 1420, and without the clamp
  # their SYNs negotiate an MSS the tunnel drops mid-stream.
  networking.nat = {
    enable = true;
    externalInterface = "eth0";
    internalInterfaces = [ "wg-dynhetz" ];
  };

  networking.firewall.extraCommands = ''
    ip46tables -A FORWARD -i wg-dynhetz -o eth0 -j ACCEPT
    ip46tables -A FORWARD -i eth0 -o wg-dynhetz -m state --state ESTABLISHED,RELATED -j ACCEPT
    ip46tables -A FORWARD -i wg-dynhetz -o eth0 -p tcp --tcp-flags SYN,RST SYN -j TCPMSS --clamp-mss-to-pmtu
    ip46tables -A FORWARD -i eth0 -o wg-dynhetz -p tcp --tcp-flags SYN,RST SYN -j TCPMSS --clamp-mss-to-pmtu
    ${ownPeerRules}
  '';
}
