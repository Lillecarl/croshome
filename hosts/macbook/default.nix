{
  config,
  inputs,
  lib,
  pkgs,
  homeArgs,
  ...
}:
let
  backbone = import ../../modules/backbone-hosts.nix;
in
{
  imports = [
    inputs.home-manager.darwinModules.home-manager
    ./ai-rebuild.nix
    ./linux-builder.nix
    ./vz-builder
    ./vz-builder-upstream
    ./linux-vm
    ./aerospace.nix
    ./borders.nix
    ./brew.nix
    ./ready.nix
    ./fuse.nix
    ./eurkey.nix
    ./power.nix
    # The darwin counterpart of the pynixd import in
    # hosts/hetztop/default.nix. The umbrella is `flake = false`, so this is
    # the source tree and no second flake is evaluated.
    ((import inputs.nixidae { }).sources.pynixd + "/nix/darwin")
    # pymacdns by path: under active development in a checkout next door,
    # so a flake input would only add a lock entry that overrides.nix
    # immediately replaced. Only this host imports it, so no other
    # evaluation reads the path.
    /Users/lillecarl/Code/pymacdns/nix/darwin-module.nix
    ./pynixd.nix
    ../../modules/secrets.nix
  ];

  system.stateVersion = 7;
  system.primaryUser = "lillecarl";

  croshome.secrets.enable = true;

  # The `dc1` WireGuard key, carried off `nub` before that machine was
  # decommissioned; it is not reissuable on demand. wg-quick applies it at
  # runtime through a generated PostUp calling `wg set`, so it never reaches
  # the world-readable /etc/wireguard/dc1.conf.
  #
  # Nothing brings the tunnel up yet. When something does, check a cold boot:
  # wg-quick's launchd daemon and the secret install are not ordered.
  sops.secrets.wg-dc1-key.sopsFile = ../../secrets/sops/dc1.yaml;

  # The dc1 tunnel, rewritten rather than copied. nub used
  # `networking.wireguard.interfaces.dc1`, which nix-darwin does not have --
  # `networking.wg-quick.interfaces` is the only WireGuard option here. The
  # values were recorded off nub before that machine lost the tunnel.
  #
  # This runs wireguard-go in userspace over a utun device, because macOS has
  # no in-kernel WireGuard. Expect worse throughput and more CPU than nub had.
  networking.wg-quick.interfaces.dc1 = {
    address = [ "10.0.250.129/24" ];

    # Read at runtime and never written into the config file: the module
    # applies it through a generated PostUp calling `wg set`, so the key stays
    # out of /etc/wireguard/dc1.conf, which is world readable.
    privateKeyFile = config.sops.secrets.wg-dc1-key.path;

    # Deliberately unset. See the resolver entry below for what replaces it.
    dns = [ ];

    peers = [
      {
        publicKey = "3dPS9vn68QIXobuU8HG7u/GlUlY0Hjs3LbH6jeq0wUc=";
        endpoint = "155.4.106.42:51820";
        # 30, as nub had it, and not the 25 that is the usual reflex.
        persistentKeepalive = 30;
        # All twelve of nub's ranges. The tunnel subnet alone would come up
        # clean and reach nothing -- no office ranges, no 100.64/22, no
        # 10.240/16 -- which is the failure mode that looks like success.
        allowedIPs = [
          "10.0.250.1/32"
          "10.0.4.0/24"
          "10.0.5.0/24"
          "10.0.10.0/24"
          "10.0.90.0/24"
          "10.0.100.0/24"
          "100.64.0.0/22"
          "10.240.0.0/16"
          "10.7.10.0/24"
          "10.7.0.0/24"
          "10.7.5.0/24"
          "10.0.95.0/24"
        ];
      }
    ];
  };

  # The second builder, on Apple's hypervisor. It runs only while a build needs
  # it, so it sits alongside the always-on QEMU one rather than replacing it --
  # and the QEMU one is also what builds this one's guest image, which is why
  # removing it is a later step and not this one.
  nix.linux-vz-builder.enable = true;

  # Upstream's vzvm-based builder, socket-activated by the module so it starts
  # on the first connection like the one above. Enabled in parallel to compare
  # against the host-store one: it runs the upstream guest off its own erofs
  # store image, which works without a case-sensitive /nix. See
  # ./vz-builder-upstream.
  nix.linux-builder-vz = {
    enable = false;
    cores = 8;
    memorySize = 12288;
    # The default 20 GiB does not fit large system closures
    # (e.g. Plasma Mobile) during image assembly.
    diskSize = 65536;
    # 15 parallel jobs OOM the 8-12 GiB guest while staging
    # multi-GB closures; keep it modest.
    maxJobs = 8;
  };

  # A persistent Linux VM for kernel-required workloads (Kubernetes and
  # friends): started and stopped by hand with `linux-vm`, never used as a
  # builder. See ./linux-vm.
  virtualisation.linux-vm.enable = true;

  # `auto` is not available here: /etc/nix/machines parses this column with
  # string2Int<unsigned int> and throws on anything else, so it is a number or
  # nothing. This is that number for this Mac (`sysctl -n hw.ncpu`), and it
  # lives in the host file rather than the module because it is a fact about
  # the machine. The VM's own vCPU count needs no such treatment -- it reads
  # hw.ncpu itself at start-up.
  nix.linux-vz-builder.maxJobs = 15;
  # Half of this Mac's 24 GiB, up from the module's 8 GiB default. A fact about
  # the machine, so it sits here next to maxJobs rather than in the module.
  #
  # Read it as a ceiling the host never gets back below while the VM runs: the
  # framework backs guest RAM lazily, so an idle guest still costs little, but
  # a guest that has once touched 12 GiB keeps it until the VM exits. That is
  # what `idleTimeout` is for.
  nix.linux-vz-builder.memory = 8192;
  # What `vzrun` logs in with. This is the public half of ~/.ssh/id_ed25519,
  # so it is checked in on purpose -- the alternative is reading a path outside
  # the repo at evaluation time, which makes the build depend on this Mac.
  nix.linux-vz-builder.authorizedKeys = [
    "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIF4AwtWUz3usygb2J6owsUJs4X2yTchIGZyI+VDE76tF"
  ];
  # Outbound SSH from inside the guest as this user (private keys enter the
  # ephemeral VM; see the option). For git-over-SSH where HTTPS is throttled.
  nix.linux-vz-builder.shareUserSshKeys = true;
  # Taste, not a builder concern, so it goes here rather than into the module.
  #
  # A module argument and not a bare attribute set: `pkgs` inside a deferred
  # module is the *guest's* package set, aarch64-linux. Reading the `pkgs` of
  # this file would put a darwin build of terminfo into a NixOS system.
  nix.linux-vz-builder.extraModules = [
    (
      { pkgs, ... }:
      {
        # kitty sets TERM=xterm-kitty, which no other machine has heard of. An
        # interactive `vzrun` from a kitty window otherwise lands in a shell
        # where every curses program says "unknown terminal type" -- clear,
        # less and any TUI included. The terminfo entry alone, not kitty.
        environment.systemPackages = [ pkgs.kitty.terminfo ];
      }
    )
  ];

  # dynami.st resolves over the tunnel, and nothing else does.
  #
  # This is what `networking.wg-quick.interfaces.dc1.dns` above would have
  # done wrong. nub scoped its resolver with `resolvectl dns dc1 10.0.250.1`,
  # which is per-interface. macOS has no equivalent, and wg-quick emulates it
  # by running `networksetup -setdnsservers` over *every* network service --
  # so all name resolution on this laptop would go to 10.0.250.1 whenever the
  # tunnel is up, on any network. Worse, the values it restores afterwards
  # live only in the running wg-quick process (darwin.bash:219-234 collect,
  # 314-319 restore), so a kill or a power loss destroys the record of what to
  # restore, not just the chance to run it.
  #
  # /etc/resolver/<domain> is the native mechanism and has no restore problem
  # to have: a store path symlinked into /etc, identical across reboots, owned
  # by activation rather than by a shell trap, and independent of whether the
  # tunnel is up. nix-darwin already generates entries in exactly this shape
  # in modules/services/dnsmasq.nix; that module simply points them at
  # localhost instead of at a remote server.
  #
  # Two things to know before debugging this:
  #
  #   * `dig` and `nslookup` do not read /etc/resolver -- they query servers
  #     directly. They will report failure while every real application works.
  #     Use `dscacheutil -q host -a name <host>.dynami.st` or `scutil --dns`.
  #   * It is honoured through getaddrinfo, so a Go binary built with
  #     CGO_ENABLED=0 uses its own resolver and ignores this. Much of nixpkgs'
  #     Go is built that way, which makes kubectl the thing to test rather
  #     than assume. If that bites, services.dnsmasq forwarding only this
  #     domain is the fallback -- global DNS then points at localhost, not at
  #     the VPN.
  #
  # With the tunnel down, dynami.st lookups fail rather than leaking to public
  # DNS. That is the right failure, but it is a change from nub.
  environment.etc."resolver/dynami.st".text = ''
    nameserver 10.0.250.1
  '';

  # dynhetz's dev proxy (pymux, aid web, <port>.<domain>) through the
  # wg-macbook-int tunnel: dnsmasq on dynhetz's tunnel address answers both.
  # The tunnel is WireGuard.app with that file imported, on demand, so it
  # registers a network service; wg-quick would not (../dynhetz/wireguard.nix).
  environment.etc."resolver/dynhetz.lillecarl.com".text = ''
    nameserver 10.101.0.1
  '';
  environment.etc."resolver/dynhetz.internal".text = ''
    nameserver 10.101.0.1
  '';

  # The backbone: a leaf of hetztop (../hetztop/backbone.nix), which routes
  # this address to dynhetz and shitbox. No BGP here; the tunnel's own route
  # covers every loopback.
  sops.secrets.wg-backbone-key = { };
  networking.wg-quick.interfaces.backbone = {
    address = [ "${backbone.hosts.macbook.address}/32" ];
    privateKeyFile = config.sops.secrets.wg-backbone-key.path;
    peers = [
      {
        # /var/lib/wireguard/wg-dynhetz.key.pub on hetztop; its wg-macbook
        # shares that key.
        publicKey = "4QjW8rIDLgZyCI382Z3LPKqnvDytycIoQ5aH8YX0g1I=";
        endpoint = "65.108.150.98:51822";
        allowedIPs = [ "10.44.0.0/24" ];
        persistentKeepalive = 25;
      }
    ];
  };
  # hetztop's dnsmasq answers on its loopback, through the tunnel.
  environment.etc."resolver/${backbone.domain}".text = ''
    nameserver ${backbone.hosts.hetztop.address}
  '';
  programs.ssh.knownHosts = lib.mapAttrs (n: h: {
    hostNames = [
      n
      "${n}.${backbone.domain}"
      h.address
    ];
    publicKey = h.hostKey;
  }) (lib.filterAttrs (_: h: h.hostKey != null) backbone.hosts);

  # The fallback, staged but off. `enable = false` means the module produces
  # nothing at all -- its whole config sits behind `mkIf cfg.enable` -- so this
  # is a settings block waiting for a decision, not a running daemon.
  #
  # Why it might be needed: /etc/resolver above is read through getaddrinfo. A
  # Go binary built with CGO_ENABLED=0 uses its own resolver, reads
  # /etc/resolv.conf, and never sees /etc/resolver -- so `dscacheutil` would
  # resolve an internal name while `kubectl` failed on the same name. dnsmasq
  # fixes that by moving the split into the *system* resolver, which every
  # program reaches whatever it links against.
  #
  # Unverified, and currently unverifiable: there is no reachable cluster over
  # this tunnel to test against. Two attempts to settle it from the binaries
  # alone both failed -- every Go binary on macOS links libSystem, so linkage
  # proves nothing, and GODEBUG=netdns=2 printed nothing without a lookup to
  # trigger. So this stays off until something actually fails.
  #
  # To turn it on, both halves have to move together:
  #
  #   services.dnsmasq.enable = true;
  #   networking.dns = [ "127.0.0.1" ];
  #   networking.knownNetworkServices = [
  #     "Wi-Fi"
  #     "Thunderbolt Bridge"
  #     "USB 10/100/1000 LAN"
  #   ];
  #
  # `knownNetworkServices` is not optional. `networking.dns` applies through
  # `networksetup -setdnsservers`, which needs a service to name, and with the
  # list empty the module warns and configures nothing
  # (modules/networking/default.nix:181).
  #
  # The upstreams are why this is safe. dnsmasq also reads /etc/resolv.conf --
  # the module passes no --no-resolv -- and with global DNS pointed at
  # 127.0.0.1 that file names dnsmasq itself. dnsmasq skips its own address,
  # which would leave it with no upstream and break every name that is not
  # dynami.st. Stating the servers here is what prevents that.
  #
  # The cost, worth knowing before flipping it: all non-dynami.st resolution
  # goes to Quad9 rather than to whatever network you are on. Split-horizon
  # DNS on a client site stops working, and captive portals may not resolve
  # until you are past them. /etc/resolver has neither problem, which is why
  # it is the one that is live.
  services.dnsmasq = {
    enable = false;
    bind = "127.0.0.1";
    port = 53;
    servers = [
      # Only this domain goes over the tunnel.
      "/dynami.st/10.0.250.1"
      # Everything else, Quad9.
      "9.9.9.9"
      "149.112.112.112"
      "2620:fe::fe"
      "2620:fe::9"
    ];
  };

  # pymacdns live, replacing the dnsmasq fallback above rather than joining
  # it: one local stub on port 53, not two. The daemon forwards to the
  # system resolvers it discovers itself (DHCP, VPN, /etc/resolver --
  # including dynami.st above), so split DNS keeps working and nothing here
  # restates upstreams.
  #
  # /etc/resolv.conf points at 127.0.0.1 through the daemon's delimited
  # block, which it removes on exit -- SIGKILL included, via the supervisor.
  # macOS regenerates that file on network changes and drops the block until
  # the daemon restarts; the failure direction is plain DHCP DNS, not silence.
  #
  # Check it with `dig @127.0.0.1 grafana.lab3.ch.se.eu.org` (the IPv6-only
  # host that started this), `sudo tail -f /var/log/pymacdns.log`, and
  # `pymacdns cache list`. Retreat with `enable = false` plus a rebuild.
  services.pymacdns = {
    enable = true;
    resolvConf = "/etc/resolv.conf";
    # The daemon runs as root; without this the socket stays 0600 and
    # `pymacdns cache` only works under sudo.
    controlSocketGroup = "staff";
    # Family, not prefix: drop whole dead address sets (AI_ADDRCONFIG
    # semantics) rather than rewriting individual answers. On this
    # machine's table it is currently a no-op -- the utun defaults and
    # the Hetzner /64 make v6 look usable -- and the pruning shows up
    # on v4-only networks instead.
    routeFilter = "family";
    # Quad9 encrypted as the default resolver: the empty domain matches
    # everything and the negative priority beats discovery. Order is
    # priority, stated here and nowhere else: DoH first (blends with
    # HTTPS on hostile networks), DoT behind it, no plaintext at all.
    # v4 before v6 inside each transport: only the Hetzner /64 is live
    # here, so the Quad9 v6 endpoints are fallback depth, not primary.
    # Both were verified unreachable from here (ConnectError, 2026-10-06).
    # Fail closed -- a Quad9 outage is a SERVFAIL, not a silent fall
    # back to cleartext. Quad9's certificate covers these IPs, so no
    # bootstrap lookup is needed.
    resolvers = [
      {
        domain = "";
        nameservers = [
          "https://9.9.9.9/dns-query"
          "https://149.112.112.112/dns-query"
          "https://[2620:fe::fe]/dns-query"
          "https://[2620:fe::9]/dns-query"
          "tls://9.9.9.9"
          "tls://149.112.112.112"
          "tls://[2620:fe::fe]"
          "tls://[2620:fe::9]"
        ];
        priority = -100;
      }
      # dc1's zone, as anslut-till-dc1.md in the Dynamist wiki delegates it.
      # Pinned so dc1 is asked first even when DHCP or a VPN also serves the
      # domain; /etc/resolver/dynami.st alone is only discovered.
      {
        domain = "dynami.st";
        nameservers = [ "10.0.250.1" ];
        priority = -100;
      }
      # No public records exist: Quad9 would answer NXDOMAIN.
      {
        domain = "dynhetz.lillecarl.com";
        nameservers = [ "10.101.0.1" ];
        priority = -100;
      }
      {
        domain = "dynhetz.internal";
        nameservers = [ "10.101.0.1" ];
        priority = -100;
      }
    ];
  };

  # HostName is unset out of the box, which lets macOS derive `hostname`
  # dynamically -- currently to garbage bytes.
  networking.hostName = "macbook";
  networking.localHostName = "not-linux"; # Bonjour: not-linux.local
  networking.computerName = "not-linux"; # Finder / AirDrop / Sharing

  # Pre-resolve Quad9 so dns.quad9.net never needs a clear-text lookup.
  #
  # Ubiquiti / other firewalls that snoop DNS can block or log the bootstrap
  # lookup for the DoH/DoT endpoint itself. With a hosts entry, getaddrinfo
  # resolves dns.quad9.net locally and no query hits the wire -- DoH/DoT
  # can then bootstrap to 9.9.9.9 / 149.112.112.112 without leaking the name.
  # TLS verification still uses the hostname, so the cert check is unaffected.
  #
  # Quad9 anycast, stable for years. Verify: `dig dns.quad9.net` should match.
  # Test after activation: `dscacheutil -q host -a name dns.quad9.net` (not
  # `dig`, which bypasses /etc/hosts and /etc/resolver) and
  # `sudo tcpdump -i any port 53` shows no query for dns.quad9.net.
  #
  # /etc/hosts is unmanaged today (see `ls -l /etc/hosts` vs `/etc/static`).
  # Adding this makes nix-darwin own it, so first activation will require
  # `sudo mv /etc/hosts /etc/hosts.before-nix-darwin` (the activation script
  # checks the hash and aborts otherwise). Include the current stock entries
  # plus the `fuse-t` line that is already on this machine.
  environment.etc.hosts.text = ''
    ##
    # Host Database
    #
    # localhost is used to configure the loopback interface
    # when the system is booting.  Do not change this entry.
    ##
    127.0.0.1	localhost
    255.255.255.255	broadcasthost
    ::1             localhost
    127.0.0.1 fuse-t
    9.9.9.9 dns.quad9.net
    149.112.112.112 dns.quad9.net
    2620:fe::fe dns.quad9.net
    2620:fe::9 dns.quad9.net
  '';

  # nix-darwin only touches users listed in knownUsers; uid must match the
  # existing account or activation refuses to touch it.
  users.knownUsers = [ "lillecarl" ];
  users.users.lillecarl = {
    name = "lillecarl";
    uid = 501;
    gid = 20; # staff
    home = "/Users/lillecarl";
    shell = pkgs.fish;
    # The public half of ~/.ssh/id_ed25519, same key hetztop and dynhetz
    # authorize. Read at build time, so the store holds the key, not a path.
    openssh.authorizedKeys.keyFiles = [ ../../lillecarl.pub ];
  };

  # Remote Login over SSH as lillecarl, key only. `enable` bootstraps Apple's
  # own sshd; `extraConfig` lands in sshd_config.d ahead of the defaults, so
  # these values win.
  services.openssh = {
    enable = true;
    extraConfig = ''
      PubkeyAuthentication yes
      PasswordAuthentication no
      KbdInteractiveAuthentication no
    '';
  };

  # /etc/zshrc still needs managing: zsh remains root's and macOS' fallback shell.
  programs.zsh.enable = true;
  programs.fish.enable = true;
  environment.shells = [
    pkgs.fish
    pkgs.zsh
  ];

  security.pam.services.sudo_local.touchIdAuth = true;

  # Applied with `hidutil` on activation; the activate-system launchd daemon
  # reapplies it at boot, which is what makes it stick.
  # Both are in units of 15ms: 15 = 225ms before repeat starts, 2 = 30ms
  # between repeats. These are the fastest values the System Settings sliders
  # offer; 10 and 1 go beyond them.
  system.defaults.NSGlobalDomain.InitialKeyRepeat = 15;
  system.defaults.NSGlobalDomain.KeyRepeat = 2;
  # Otherwise holding a letter key opens the accent picker instead of repeating.
  system.defaults.NSGlobalDomain.ApplePressAndHoldEnabled = false;
  # ctrl+cmd drag moves a window from anywhere on it, not just the title bar.
  system.defaults.NSGlobalDomain.NSWindowShouldDragOnGesture = true;

  system.keyboard.enableKeyMapping = true;
  # macOS owns the hardware-specific Ctrl/Fn and Caps/Escape mapping through
  # System Settings. It records the verified map in the per-host preference
  # domain, where it covers both Fn event variants on this M5 Pro keyboard.
  system.keyboard.swapLeftCtrlAndFn = false;
  # system.keyboard.nonUS.remapTilde tried to fix the ISO section key
  # (left of 1) the same way as swapLeftCtrlAndFn above: relabel its raw HID
  # usage before macOS turns it into a virtual keycode. Confirmed live with
  # `hidutil property --get UserKeyMapping` and confirmed to do nothing --
  # this Mac's built-in keyboard driver resolves that key by hardware
  # position, not by the HID usage hidutil can relabel. ./eurkey.nix fixes it
  # below that instead, in the keyboard layout itself.

  # Symlinked into /Library/Fonts/Nix Fonts, so every user and every
  # application sees the font, and it is there before home-manager activates.
  # ../../home/fonts.nix holds the Linux half and installs nothing here, to
  # keep macOS from registering the same three families twice.
  fonts.packages = [ pkgs.nerd-fonts.hack ];

  # nixpkgs' default `nix` tracks the conservative release; take the newest one
  # nixpkgs ships instead.
  #
  # nix-uds-local-fs.patch is huggorm's copy (nixidae huggorm/nix/patches): it
  # adds `local-fs=false` to `unix://`. The build hook runs in this daemon, and
  # it copies outputs back from pynix's Linux builder VM through such a store.
  nix.package = pkgs.nixVersions.latest.appendPatches [
    ./nix-uds-local-fs.patch
  ];

  nix.settings = {
    experimental-features = [
      "nix-command"
      "flakes"
      "ca-derivations"
      "dynamic-derivations"
      # pydd builds jj-hunk in recursive mode; without it no machine qualifies.
      "recursive-nix"
      "configurable-impure-env"
    ];
    trusted-users = [ "@admin" ];

    # NixOS marks its small generated files -- unit files, /etc fragments --
    # `allowSubstitutes = false`, because building them is cheaper than a round
    # trip. That reasoning holds only where they can be built. On a Mac they
    # are aarch64-linux and cannot be, so the flag turns a fetch into a hard
    # platform mismatch: it is what made the Linux builder need 215 local
    # builds instead of 21. Fetching them costs a couple of MiB.
    always-allow-substitutes = true;

    # The plain names, not extra-*. These options are lists, so the module
    # system merges the definitions: nixpkgs states cache.nixos.org and this
    # appends to it. It does not replace it.
    #
    # `extra-*` appends too, so the nix.conf was already correct. What it did
    # not do is reach `config.nix.settings.substituters`, which stayed at
    # cache.nixos.org alone. Anything that reads that option to pass the
    # setting on -- the way ./vz-builder/default.nix hands the guest this
    # host's experimental-features -- saw no cache at all. Matches hetztop.
    substituters = [ "https://lillecarl.cachix.org" ];
    trusted-public-keys = [
      "lillecarl.cachix.org-1:NN/LLMg7mbyvZCu32Qlo8LpSHqNw7Rr3VBCEYQvRpT0="
    ];

    # Defaults to true on darwin, where the store normally sits on a
    # case-insensitive volume: two paths in one NAR that differ only in case
    # cannot both exist, so Nix renames the later ones to `foo~nix~case~hack~1`
    # on unpack and undoes it when re-serialising. The store is on a
    # case-sensitive subvolume here, so the collision cannot happen and the
    # mangling is pure noise -- and anything reading the store directly (a
    # compiler looking for a header, a grep) sees the real names.
    #
    # Only affects unpacking from here on. Any path already on disk with a
    # hacked name keeps it and will re-serialise wrong, so a store that has
    # been through both settings is worth a `nix store verify` if something
    # looks off; a freshly reinstalled one has nothing to convert.
    use-case-hack = false;

    # Off by default on darwin; Nix drives Seatbelt (sandbox-exec) here rather
    # than namespaces. "relaxed" sandboxes everything but lets a derivation
    # marked __noChroot opt out.
    sandbox = "relaxed";
  };

  # Expose the locked nixpkgs at a stable path, and point both the channel-style
  # lookup and the flake registry at it.
  environment.etc.nixpkgs.source = inputs.nixpkgs.outPath;
  nix.nixPath = [ "nixpkgs=/etc/nixpkgs" ];
  # Not /etc/nixpkgs: a `path:` registry entry is copied into the store without
  # resolving symlinks, and /etc/nixpkgs is one, so flake lookups landed on a
  # symlink instead of a tree. `flake` pins the store path plus narHash/rev.
  nix.registry.nixpkgs.flake = inputs.nixpkgs;

  home-manager = {
    useGlobalPkgs = true;
    useUserPackages = true;
    backupFileExtension = "hm-bak";
    extraSpecialArgs = homeArgs;
    users.lillecarl = import ./home.nix;
  };
}
