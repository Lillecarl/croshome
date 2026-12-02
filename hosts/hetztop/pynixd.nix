{
  config,
  pkgs,
  lib,
  ...
}:
let
  httpCache = url: {
    type = "http-binary-cache";
    inherit url;
  };
in
{
  # dynhetz's pynixd listener (../dynhetz/pynixd.nix), not its sshd: port 2234,
  # with pynixd's own host key. It admits this machine's SSH host key as an
  # admin client, user `hetztop`.
  environment.etc."pynixd/builders/dynhetz.known_hosts".text = ''
    [dynhetz.ch.se.eu.org]:2234 ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIAtGLJv5RjzUuOGWnsaTREsnAj6xVppAnegaXWfkJHHl
  '';

  # `replace` needs Nix 2.35: the upstream socket unit relies on the
  # `nix-daemon.socket` name in LISTEN_FDNAMES, which 2.34 does not send.
  nix.package = pkgs.nixVersions.latest;

  nix.settings = {
    # Nix asks only pynixd's HTTP cache, which races the stores below at once.
    # mkForce: NixOS adds cache.nixos.org.
    substituters = lib.mkForce [ "http://127.0.0.1:8080" ];
    # Mirrors the local store's system_features below.
    system-features = [
      "nixos-test"
      "benchmark"
      "big-parallel"
      "kvm"
      "uid-range"
      "recursive-nix"
      "ca-derivations"
      "dynamic-derivations"
    ];
  };

  # The pynixd fallback has no HTTP cache, so Nix asks the caches directly.
  specialisation.nix-daemon.configuration.nix.settings.substituters = lib.mkOverride 40 (
    lib.mapAttrsToList (_: store: store.url) (
      lib.filterAttrs (_: store: store.type or null == "http-binary-cache") config.services.pynixd.settings.stores
    )
  );

  services.pynixd = {
    enable = true;
    # pynixd takes the daemon socket; nix-daemon waits behind it as the way back.
    mode = "replace";
    # No build and no daemon needed to leave pynixd:
    #   /run/current-system/specialisation/nix-daemon/bin/switch-to-configuration test
    fallback = true;
    settings = {
      log_level = "INFO";
      plugins = [ "/etc/pynixd/filter.py" ];
      http_host = "127.0.0.1";
      http_port = 8080;

      # Daemonless with SQLite: pynixd opens the store at `/` and runs each
      # build itself. No `postgres`, so the database is `db/db.sqlite`.
      pressure.build_cgroup = "/sys/fs/cgroup/system.slice/pynixd.service";
      stores.local = {
        daemon = false;
        managed = true;
        pynixd_writes = true;
        systems = [ "x86_64-linux" ];
        system_features = lib.unique config.nix.settings.system-features;
      };

      # Every build goes here: nix.conf sets max-jobs = 0
      # (./remote-builder.nix), and pynixd's default `no_local_jobs =
      # remote-only` runs nothing locally under it. Also the first substituter.
      stores.dynhetz = {
        type = "ssh-subprocess";
        host = "dynhetz.ch.se.eu.org";
        port = 2234;
        username = "hetztop";
        known_hosts = "/etc/pynixd/builders/dynhetz.known_hosts";
        client_keys = [ "/etc/ssh/ssh_host_ed25519_key" ];
        # What dynhetz builds itself or places on its own stores.
        systems = [
          "x86_64-linux"
          "aarch64-linux"
          "aarch64-darwin"
        ];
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
        priority = 2.0;
        # Its load is its own builders', which dynhetz's pynixd places itself.
        monitor = false;
        probe = false;
      };

      # The same listener again, as a substituter: pynixd asks only stores
      # with `no_schedule` for a path, so the builder above alone answered
      # "no substituter" for a system dynhetz had just built.
      stores.dynhetz-cache = {
        inherit (config.services.pynixd.settings.stores.dynhetz)
          type
          host
          port
          username
          known_hosts
          client_keys
          ;
        no_schedule = true;
        monitor = false;
        probe = false;
      };

      stores.cache-nixos-org = httpCache "https://cache.nixos.org";
      stores.lillecarl-cachix = httpCache "https://lillecarl.cachix.org";
    };
  };
}
