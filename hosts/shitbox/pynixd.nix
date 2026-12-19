# Daemonless pynixd owns this store and schedules every build: here, under
# QEMU for aarch64, or on dynhetz. nix-daemon waits behind it as the way back,
# with ./dynhetz.nix's builders:
#   /run/current-system/specialisation/nix-daemon/bin/switch-to-configuration test
{ config, lib, ... }:
let
  httpCache = url: {
    type = "http-binary-cache";
    inherit url;
  };
  features = lib.unique config.nix.settings.system-features;
  acceptorPort = 2235;
in
{
  environment.etc."pynixd/builders/macbook.pub".source = ../../lillecarl.pub;
  # The backbone reaches shitbox through the tunnel to hetztop.
  networking.firewall.interfaces.wg-hetztop.allowedTCPPorts = [ acceptorPort ];

  # Nix asks only pynixd's HTTP cache, which races the stores below.
  # mkForce: NixOS and ./dynhetz.nix add their own.
  nix.settings.substituters = lib.mkForce [ "http://127.0.0.1:8080" ];
  nix.settings.extra-substituters = lib.mkForce [ ];

  # The fallback has no HTTP cache: Nix asks the caches and dynhetz directly.
  specialisation.nix-daemon.configuration.nix.settings = {
    substituters = lib.mkOverride 40 [
      "ssh-ng://dynhetz-nix?trusted=1&priority=50"
      "https://cache.nixos.org"
    ];
    extra-substituters = lib.mkOverride 40 [ "https://packages.domicile-desktop.com/nix" ];
  };

  services.pynixd = {
    enable = true;
    # pynixd takes the daemon socket; nix-daemon waits behind it.
    mode = "replace";
    fallback = true;
    settings = {
      log_level = "INFO";
      plugins = [ "/etc/pynixd/filter.py" ];
      http_host = "127.0.0.1";
      http_port = 8080;

      # Daemonless with SQLite: pynixd opens the store at `/` and runs each
      # build itself. aarch64 runs under QEMU (binfmt, ../../profiles/nixos/base.nix).
      pressure.build_cgroup = "/sys/fs/cgroup/system.slice/pynixd.service";
      stores.local = {
        managed = true;
        systems = [
          "x86_64-linux"
          "aarch64-linux"
        ];
        # QEMU is slow: the MacBook or dynhetz take aarch64-linux when either can.
        last_resort_systems = [ "aarch64-linux" ];
        # domicile-build-runner among them: the fork's runner builds stay here.
        system_features = features;
        # Without these pynixd only plans, and nothing collected: on
        # 2026-12-19 the root filled to 497 of 500G with 126 GiB dead.
        # Dead and unreferenced for three days may go; over the target every
        # dead path may, heaviest and longest idle first. Rooted paths stay.
        gc_max_age = 3 * 86400;
        gc_allow_execute = true;
        gc_target_usage = 0.8;
      };
      # Starts a bounded pass between the hourly ones; the target above ends it.
      gc_high_watermark = 0.85;

      # The MacBook registers here over the backbone (../macbook/pynixd.nix)
      # and builds aarch64-linux natively in its VZ guest.
      reverse_acceptor = {
        enabled = true;
        # Every address: the backbone loopback may come up after pynixd. The
        # firewall admits the port on the tunnel alone.
        port = acceptorPort;
        authorized_builder_keys = [ "/etc/pynixd/builders/macbook.pub" ];
      };

      # dynhetz's sshd over WireGuard as lillecarl, whom its store trusts.
      # Spelled out: pynixd connects with asyncssh, which reads no Host alias
      # from ssh_config. The host key is ./dynhetz.nix's knownHosts entry.
      stores.dynhetz = {
        type = "ssh-subprocess";
        host = "10.100.0.1";
        port = 22;
        username = "lillecarl";
        client_keys = [ "/home/lillecarl/.ssh/id_ed25519" ];
        known_hosts = "/etc/ssh/ssh_known_hosts";
        systems = [
          "x86_64-linux"
          "aarch64-linux"
        ];
        # dynhetz's own `system-features` (../dynhetz/default.nix). pydd's
        # jj-hunk needs recursive-nix and ca-derivations, which only it has.
        system_features = [
          "nixos-test"
          "benchmark"
          "big-parallel"
          "kvm"
          "uid-range"
          "recursive-nix"
          "ca-derivations"
          "dynamic-derivations"
        ];
        # Under the MacBook for aarch64-linux: dynhetz sends that system on to
        # sg1's build pods, where a build that runs bwrap with its own pid
        # namespace fails (nixidae/nixidae#1965).
        system_score_penalty."aarch64-linux" = 5000;
        # Its load is its own pynixd's to place.
        monitor = false;
        probe = false;
      };

      # The same, as a substituter: pynixd asks only `no_schedule` stores for
      # a path.
      stores.dynhetz-cache = {
        inherit (config.services.pynixd.settings.stores.dynhetz)
          type
          host
          port
          username
          client_keys
          known_hosts
          ;
        no_schedule = true;
        monitor = false;
        probe = false;
      };

      stores.cache-nixos-org = httpCache "https://cache.nixos.org";
      stores.domicile = httpCache "https://packages.domicile-desktop.com/nix";
    };
  };
}
