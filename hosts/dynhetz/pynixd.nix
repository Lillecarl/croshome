{
  config,
  pkgs,
  lib,
  inputs,
  ...
}:
let
  httpCache = url: {
    type = "http-binary-cache";
    inherit url;
  };

  # nix-community's aarch64 builders, for capability only: `last_resort`
  # sends them a derivation only when no other healthy store supports its
  # system and features, never to shed load. Shared machines, so no probe
  # builds, no monitor agent, and no connection held while idle. Every
  # trusted user there can write to that store, so an output built there is
  # only as trustworthy as they are. x86_64 stays off them; that would be
  # offloading. The login is
  # the user's key, the one nix-community registered; pynixd runs as root
  # and reads it.
  nixCommunity =
    {
      host,
      system,
      features,
    }:
    {
      type = "ssh-subprocess";
      inherit host;
      username = "lillecarl";
      known_hosts = "/etc/pynixd/builders/nix-community.known_hosts";
      client_keys = [ "/home/lillecarl/.ssh/id_ed25519" ];
      last_resort = true;
      monitor = false;
      probe = false;
      persistent_connection = false;
      feature_matrix.${system} = features;
    };
in
{
  # Host keys as published at https://nix-community.org/community-builders/,
  # matching ssh-keyscan on 2026-10-22.
  environment.etc."pynixd/builders/nix-community.known_hosts".text = ''
    aarch64-build-box.nix-community.org ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIG9uyfhyli+BRtk64y+niqtb+sKquRGGZ87f4YRc8EE1
    darwin-build-box.nix-community.org ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIKMHhlcn7fUpUuiOFeIhDqBzBNFsbNqq+NpzuGX3e6zv
  '';

  # The MacBook builder's public key, pinned by reverse_acceptor below.
  # Public, so it commits like ../../lillecarl.pub itself: it is that same
  # key, shared with this machine's user. A missing file fails the daemon
  # at startup, never silently.
  environment.etc."pynixd/builders/macbook.pub".source = ../../lillecarl.pub;
  # SG1 pynixd-0's host key: the public half of Secret nixkube/ssh-key,
  # matching ssh-keyscan on 2026-11-26.
  environment.etc."pynixd/builders/sg1-pynixd.known_hosts".text = ''
    pynixd.sg1.ch.se.eu.org ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIJUrpNJ1Gj2XhIdESE9o8MRAjXIsdFrXwpxcMxY56FbZ
  '';
  # nixidae's GitHub Actions runners, as a trusted client of the listener
  # below: they build here and substitute from here. The private half is the
  # repository secret PYNIXD_BUILDER_KEY.
  environment.etc."pynixd/clients/gha-builder.pub".source = ./gha-builder.pub;
  # Dynamist colleagues, as trusted clients of the same listener.
  environment.etc."pynixd/clients/dynamist.pub".source = ./pynixd-clients.pub;
  # hetztop's pynixd, which logs in with that machine's SSH host key to
  # build and substitute here (../hetztop/pynixd.nix).
  environment.etc."pynixd/clients/hetztop.pub".text = ''
    ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIM84ek07rVn/Bj5dvmrhk96xpzbR+FUVu3ob8rmBV9VX root@hetztop
  '';

  # The listener's host key, made once so the runners can pin it.
  # pynixd would make an RSA key of its own, but only at its first start.
  systemd.services.pynixd-ssh-keygen = {
    description = "Make pynixd's SSH host key and its public half";
    wantedBy = [ "pynixd.service" ];
    before = [ "pynixd.service" ];
    path = [ pkgs.openssh ];
    serviceConfig = {
      Type = "oneshot";
      StateDirectory = "pynixd-ssh";
      StateDirectoryMode = "0755";
      UMask = "0077";
    };
    script = ''
      key=/var/lib/pynixd-ssh/ssh_host_ed25519_key
      [ -e $key ] || ssh-keygen -q -t ed25519 -N "" -C pynixd@dynhetz -f $key
      chmod 0644 $key.pub
    '';
  };

  # The acceptor below faces the internet. Same shape as services that
  # open their own port (../ttyd.nix): the rule lives with the service.
  networking.firewall.allowedTCPPorts = [
    2234
    2235
  ];

  # Nix 2.35 names the socket-activated descriptor `nix-daemon.socket` in
  # LISTEN_FDNAMES, and nix-daemon-fallback.socket relies on that name. Under
  # 2.34 the socket activates on nothing and every client hangs.
  nix.package = pkgs.nixVersions.latest;

  # The AWS key of IAM user pynixd-cloud-builder, an AWS shared credentials
  # file. Its inline policy only launches, tags and terminates instances
  # tagged pynixd-cloud-builder=true in eu-north-1.
  #
  # The same file holds profile `r2`: the Cloudflare R2 token the cold tier
  # below uses (nixidae/nixidae#1417).
  sops.secrets.pynixd-aws = { };
  # The cold tier signs what it uploads with this key. Public half:
  # dynhetz-cold-1:5AkgT7+0BQGIPYS1/WjB1EYt+cjCHQyf3lzCeMwvZB8=
  sops.secrets.pynixd-cold-key = { };
  sops.secrets.pynixd-r2-endpoint = { };
  # The bearer token for SG1's VictoriaTraces (OTLP ingest and the Jaeger
  # API at https://traces.sg1.dynamist.cloud), the raw token without "Bearer ".
  # SG1 generates it (solid-kubernetes components/vm/traces, "Access from
  # outside"); this is a copy, to replace after an SG1 rebuild.
  sops.secrets.victoriatraces-sg1-token = { };
  # The NoMac (nomac.app) API key that starts the macOS builders below.
  sops.secrets.nomac-api-key.sopsFile = ../../secrets/sops/user.yaml;
  systemd.services.pynixd.environment = {
    AWS_SHARED_CREDENTIALS_FILE = config.sops.secrets.pynixd-aws.path;
    AWS_CONFIG_FILE = config.sops.secrets.pynixd-aws.path;
  };

  # Nix asks only pynixd's HTTP cache (./default.nix), which is down in the
  # fallback. There Nix asks the caches pynixd raced instead: every
  # `http-binary-cache` store below, in turn. Above ./default.nix's mkForce.
  specialisation.nix-daemon.configuration.nix.settings.substituters = lib.mkOverride 40 (
    lib.mapAttrsToList (_: store: store.url) (
      lib.filterAttrs (_: store: store.type or null == "http-binary-cache") config.services.pynixd.settings.stores
    )
  );

  # Above the 16 cores, because pynixd limits the running builds itself, from
  # the pressure on the host. nix-daemon has no such limit, so the fallback
  # keeps one build per core.
  nix.settings.max-jobs = 64;
  specialisation.nix-daemon.configuration.nix.settings.max-jobs = lib.mkForce "auto";

  services.pynixd = {
    enable = true;
    # `replace`: pynixd takes /nix/var/nix/daemon-socket/socket, manages the
    # store and runs the builds itself. The module masks Nix's own two units,
    # so switch-to-configuration moves the sockets in both directions with no
    # hand step.
    #
    # If pynixd misbehaves, Nix's own daemon is installed and stopped:
    #   systemctl start nix-daemon-fallback.socket
    #   nix --store unix:///nix/var/nix/daemon-socket/upstream ...
    mode = "replace";
    # The way back if daemonless pynixd breaks, with no build and no daemon:
    #   /run/current-system/specialisation/nix-daemon/bin/switch-to-configuration test
    # `test` keeps the boot entry, so a reboot returns to pynixd.
    fallback = true;
    # With Nix's evaluator in it, for `rules` below.
    package = (import inputs.nixidae { inherit pkgs; }).pynixd.packages.pynixd-nel;
    settings = {
      log_level = "INFO";
      plugins = [ "/etc/pynixd/filter.py" ];
      # Which single builds go to a pool, for every trusted client: pynixd docs/guides/build-routes.md. A client can send
      # a rule of its own (`--option pynixd-rule`), or leave this one out (`--option pynixd-host-rules false`).
      rules = {
        plugin.factory = "pynixd_nel:Nel";
        files = [ ./chromium-pool.nix ];
      };
      # Each build's life as spans in SG1's VictoriaTraces (nixidae/nixidae#1570).
      # Read them with the Jaeger API: /select/jaeger/api/traces?service=pynixd-dynhetz,
      # with `start` and `end` in microseconds.
      tracing = {
        endpoint = "https://traces.sg1.dynamist.cloud/insert/opentelemetry/v1/traces";
        bearer_token_file = config.sops.secrets.victoriatraces-sg1-token.path;
        service_name = "pynixd-dynhetz";
      };
      # Evidence phase for age-based GC: the hourly loop runs, but deletes
      # are refused (`GCNotPermittedError`) until the liveness mirror shows
      # sustained zero-divergence. The refused passes log as
      # `gc_execute_not_permitted`, which is the interlock proving itself,
      # and the differential logs beside them as `gc_liveness_agreement`
      # or `gc_liveness_divergence`.
      gc_enabled = true;
      # Seconds between liveness differential checks. Each wake refreshes
      # the mirror -- cheap, no locks -- and at most one trace per interval
      # asks Nix what is alive, which traces the roots under the garbage
      # collector lock like a dry-run. A flapping link refreshes without
      # tracing, so generation churn cannot hold the lock continuously.
      # The traces buy agreement points for the cutover; the mirror they
      # compare against is what OP101 plans from.
      gc_liveness_interval = 3600;
      # Trigger: usage fraction that starts a bounded GC drive between
      # schedules. At 0.75 with a target of 0.70 a pass had nothing old left
      # to delete and took paths used a minute before. The drive runs
      # bounded passes back to back down to the store's target, and that
      # gap is the hysteresis. Shares one gc_cooldown window (900s) with
      # scheduled passes, so a hovering disk fires at most once per window.
      gc_high_watermark = 0.82;
      # Each placement decision, with every score term and the expected
      # seconds per store, into the store database: the evidence for why a
      # build went where it went (nixidae/nixidae#1070). Rows older than a
      # week go in chunks.
      placement_trace.enabled = true;
      # Keep short builds here. Re-scored over 352 traced decisions
      # (nixidae/nixidae#1125), pricing each store's whole expected time at
      # 50 points a second, and counting the CPU points in full only from a
      # 5 s build, keeps 81-85 % of builds local and halves the expected
      # time lost against the fastest store. A 200 ms build takes 600 ms on
      # sg1. A build costs one core's share, so a store fills at its core
      # count and not after one build per pass, and local wins a tie.
      # One build in ten goes to another candidate, so an estimate that went
      # stale gets new builds: the median reads a store's 20 newest.
      ranking = {
        time_penalty_per_second = 50;
        cpu_reference_seconds = 5;
        per_core_load = true;
        local_wins_ties = true;
        explore_share = 0.1;
        # Admission is the pressure build limit's (it reads the build cgroup now); the score only orders stores.
        # At 0, `per_core_load` counts a running build twice, as lost idle CPU and as a core's share, so local
        # dropped out at about 8 of 16 cores while its limit stood at 16 (nixidae/nixidae#1808).
        min_schedule_score = -1000000;
      };
      # A store gets a build scheduled to it only when it has a feature
      # matrix. With none, pynixd probes the daemon with test builds at
      # startup and, until that finishes, refuses every build with "no
      # feature_matrix (not probed)". On a busy store the probe also overruns
      # systemd's start timeout, so pynixd never reaches READY at all.
      # Declaring the matrix gives the local store one outright: scheduled,
      # and no probe. Features mirror nix.settings.system-features on this
      # host (./default.nix).
      #
      # Daemonless (nixidae/nixidae#1155): pynixd opens the store and runs
      # every build itself, each in a cgroup below its own unit. The store at
      # `/` reads as the system daemon's unless `managed` says it is pynixd's.
      pressure.build_cgroup = "/sys/fs/cgroup/system.slice/pynixd.service";
      stores.local = {
        managed = true;
        systems = [ "x86_64-linux" ];
        system_features = [
          "nixos-test"
          "benchmark"
          "big-parallel"
          "kvm"
          "uid-range"
          # Mirrors nix.settings.system-features: pydd's planner builds
          # need the daemon socket, and without this the scheduler refuses
          # them with "no compatible store".
          "recursive-nix"
          # A floating CA output asks for ca-derivations even unnamed
          # (pynixd/system_features.py), so a store without it is refused.
          "ca-derivations"
          "dynamic-derivations"
          # Experimental: the scheduler places containerfile builds by this
          # list, and this store runs no probe.
          "containerfile"
        ];
        derivation_plugins = [ { kind = "containerfile"; } ];
        # Dead and unreferenced for a day may be collected. A week planned
        # nothing on a three-day-old tracker, which is the safe direction
        # but also the useless one; a day matches what the access table
        # actually remembers. Liveness still beats age: rooted paths stay
        # whatever their timestamp says.
        gc_max_age = 86400;
        # A pass goes by size times idle time, so without this a large path
        # goes minutes after its last use. Used in the last 6 hours: it goes
        # after the older ones, unless those free too little.
        gc_min_life = 6 * 3600;
        # Permitted by operator decision 2026-10-05 after dry-run plans
        # showed zero overlap with the running system: planning stays free,
        # and EXECUTE now deletes what the plan names, vetoed roots aside.
        # Set back to false to refuse deletes again; nothing else changes.
        gc_allow_execute = true;
        # Floor: collection passes stop once freed bytes project usage
        # under this fraction. It ends the relief that gc_high_watermark
        # starts; without it a triggered pass is unbounded.
        gc_target_usage = 0.78;
        # New paths are flushed together at least once a minute, not one by
        # one: a new .drv cost 100 to 260 ms (nixidae/nixidae#1080). A power
        # cut can damage what the last step had not reached; the next start
        # checks those paths. Plain nix-daemon never flushes them.
        sync = "background";
      };

      # The upstream caches live here, not in nix.conf: Nix asks only
      # pynixd's cache (./default.nix), which races these at once. With
      # them in nix.conf too, Nix asked each in turn after pynixd missed,
      # 1.2 s before every new local build (nixidae/nixidae#1125).
      stores.cache-nixos-org = httpCache "https://cache.nixos.org";
      stores.lillecarl-cachix = httpCache "https://lillecarl.cachix.org";
      stores.nixkube-cachix = httpCache "https://nixkube.cachix.org";
      stores.cyberus-linux = httpCache "https://cache.cyberus-linux.com";
      stores.kubernetes4nix-cachix = httpCache "https://kubernetes4nix.cachix.org";
      # aarch64 CUDA builds (torch, nccl, cudnn, magma) for sg1's GX10s,
      # redistributed under NVIDIA's licence. Without it here, every one
      # of them counted as missing and went to a builder: hours on the
      # GX10s for torch and magma (2026-11-02).
      stores.flox = httpCache "https://cache.flox.dev";

      # The cold tier (nixidae/nixidae#1417): a path the GC would delete is
      # uploaded here first, and a client that needs it again gets it back
      # through pynixd. R2, EU jurisdiction, no egress fees.
      stores.r2-cold = {
        type = "s3-binary-cache";
        bucket = "dynhetz-store";
        # The endpoint names the Cloudflare account: a secret, not settings.
        endpoint_file = config.sops.secrets.pynixd-r2-endpoint.path;
        region = "auto";
        addressing_style = "path";
        profile = "r2";
        secret_key = config.sops.secrets.pynixd-cold-key.path;
        gc_cold = true;
        # The bucket has no lifecycle rule, so nothing removes an object but
        # a person: trust the record, and skip a HEAD per path before each
        # delete.
        gc_cold_verify = false;
      };

      # SG1's central pynixd (solid-kubernetes, nixkube/pynixd-0), as a
      # builder and a substituter. It builds in its in-cluster builder Jobs
      # and build pods, never in the node daemons. Every sg1 kubeapply
      # pushes its closure there; without this store, a path GC'd here was
      # built again on SG1 although SG1 held it (2026-11-26).
      stores.sg1-pynixd = {
        type = "ssh-subprocess";
        host = "pynixd.sg1.ch.se.eu.org";
        username = "nix";
        known_hosts = "/etc/pynixd/builders/sg1-pynixd.known_hosts";
        client_keys = [ "/home/lillecarl/.ssh/id_ed25519" ];
        # What the builder Jobs declare (nix.conf system-features). No kvm:
        # the pods have no /dev/kvm, so a VM test stays here.
        systems = [
          "x86_64-linux"
          "aarch64-linux"
        ];
        system_features = [
          "nixos-test"
          "benchmark"
          "big-parallel"
          # Each floating content-addressed build asks for it, named or not:
          # pydd's npm and Python packages, a third of the builds here.
          "ca-derivations"
        ];
        # Its load is the builders', which sg1's pynixd places itself.
        monitor = false;
        probe = false;
        # pynixd's own asyncssh listener has no MaxSessions; sg1 caps its own
        # build pods, so this only bounds idle channels (nixidae/nixidae#1808).
        max_connections = 256;
      };

      stores.nix-community-aarch64-linux = nixCommunity {
        host = "aarch64-build-box.nix-community.org";
        system = "aarch64-linux";
        features = [
          "kvm"
          "nixos-test"
          "big-parallel"
          "benchmark"
        ];
      };
      # Off until pynixd limits a store's start (nixidae/nixidae#2377): a
      # builder that takes the login and then answers nothing keeps every
      # build and cache question waiting. On 2026-12-28 this one did.
      stores.nix-community-aarch64-darwin = lib.mkIf false (nixCommunity {
        host = "darwin-build-box.nix-community.org";
        system = "aarch64-darwin";
        features = [
          "apple-virt"
          "nixos-test"
          "big-parallel"
          "benchmark"
        ];
      });

      # Reverse builder acceptor, for the MacBook as a roaming
      # aarch64-darwin builder. Public port, pinned builders: anyone may
      # connect, but only the pinned MacBook key registers -- a rogue key
      # registers nothing. Pre-auth exposure is noise and DoS, not trust.
      # The MacBook side (reverse_initiator, hosts/macbook/pynixd.nix)
      # dials this port and registers itself when online; the scheduler
      # picks it up dynamically.
      reverse_acceptor = {
        enabled = true;
        # Default host (every interface, v4 and v6) on purpose.
        port = 2235;
        authorized_builder_keys = [
          "/etc/pynixd/builders/macbook.pub"
        ];
      };

      # Builders on demand as EC2 spot instances (nixidae/nixidae#1198). A
      # build that needs `aws-spot` launches one; it installs pynixd at boot,
      # registers through the acceptor above with a one-time join token, and
      # ends after 5 minutes with no build. The builder also powers itself off
      # after 10 quiet minutes, so a dead dynhetz leaves nothing running.
      # Every resource carries pynixd-cloud-builder=true.
      #
      # `mandatory_features` while we test: only a build that asks for
      # `aws-spot` launches a builder or runs on one. Drop it to let them
      # take general load.
      provisioning = {
        provider = "ec2";
        acceptor_host = "dynhetz.ch.se.eu.org";
        acceptor_port = 2235;
        ec2 = {
          region = "eu-north-1";
          # 4 vCPU spot there on 2026-11-17: x86 about $0.03-0.05/h,
          # Graviton about $0.03-0.04/h.
          templates.spot-x86 = {
            instance_types = [
              "c7i.xlarge"
              "m7a.xlarge"
              "c6i.xlarge"
              "c7a.xlarge"
            ];
            root_gib = 64;
            max_lifetime = 2 * 3600;
          };
          templates.spot-arm = {
            arch = "aarch64";
            instance_types = [
              "c7g.xlarge"
              "m7g.xlarge"
              "c8g.xlarge"
              "c6g.xlarge"
            ];
            root_gib = 64;
          };
          # Chromium-sized aarch64 builders, in order of preference: a launch
          # tries each in the store volume's zone, then each elsewhere. Every
          # type is its own spot pool, so a long list gets capacity where a
          # short one is refused (eu-north-1a refused the first four at 4 of
          # 5 launches on 2026-12-22). 192 Graviton4 cores first, the leanest
          # memory first; then 96 cores, the next size Graviton has. Spot in
          # eu-north-1a on 2026-12-22, $/h: c8g.metal-48xl 0.90, m8g.metal-48xl
          # 1.02, c8g.48xlarge 1.04, r8g.metal-48xl 1.20, c8gn.48xlarge 1.32,
          # i8g.metal-48xl 1.72, i8g.48xlarge 1.88, m8g.48xlarge 1.91,
          # i8ge.48xlarge 2.39, r8g.48xlarge 2.55; 96 cores 0.46-0.89. Left
          # out: x8g (3 TiB of memory a build does not use), c8gd/m8gd
          # (3.2-3.7), c9g/m9g (Graviton5, no spot offer in the region).
          # A source tree, its build and the store fit in 600 GiB.
          templates.spot-arm-big = {
            arch = "aarch64";
            instance_types = [
              "c8g.metal-48xl"
              "c8g.48xlarge"
              "m8g.metal-48xl"
              "m8g.48xlarge"
              "c8gn.48xlarge"
              "r8g.metal-48xl"
              "r8g.48xlarge"
              "i8g.metal-48xl"
              "i8g.48xlarge"
              "i8ge.48xlarge"
              "c8g.metal-24xl"
              "c8g.24xlarge"
              "m8g.metal-24xl"
              "m8g.24xlarge"
              "c8gn.24xlarge"
              "r8g.metal-24xl"
              "r8g.24xlarge"
              "i8g.24xlarge"
            ];
            root_gib = 600;
            max_lifetime = 6 * 3600;
            # All of /nix (store, impure cache trees) on one gp3 volume that
            # outlives the instances, so the next builder starts warm. About
            # $55 a month at rest (User, 2026-12-22). pynixd
            # docs/design/remembered-store.md.
            store_volume = {
              size_gib = 300;
              iops = 6000;
              throughput = 500;
            };
            # The research installer, which knows `--derivation-plugins` and
            # a ticket's `deferred_optimise`. The lab bucket serves it only through
            # the default VPC's S3 gateway endpoint, where the builders run.
            installer_url = "https://claude-impure-cache-lab-86ad2d7b.s3.eu-north-1.amazonaws.com/installer/pynixd-aarch64-linux.tar.zst";
          };
          # The same machines with NVMe disks of their own, in any zone. Build
          # trees and large results live in a private S3 bucket. On trial beside
          # the volume (nixidae/nixidae#2465, pynixd docs/design/cache-in-a-bucket).
          # On a new gp3 volume an edit waited 92 s for its tree, 2026-12-30.
          # Spot that day, $/h: c8gd 1.02-1.05 in 1b, m8gd 1.18-1.23 in 1c.
          # It names no installer: the release has the pynixd that knows `bucket`.
          templates.spot-arm-big-s3 = {
            inherit (config.services.pynixd.settings.provisioning.ec2.templates.spot-arm-big)
              arch
              max_lifetime
              ;
            instance_types = [
              # A disk of their own first. With the volume below, which the
              # others need, a c8g costs about the same ($0.82 and the volume
              # against $1.02 in 1b, 2026-12-31), and AWS refused all three
              # others at each of the four launches that asked that day.
              "c8gd.metal-48xl"
              "c8gd.48xlarge"
              "c8g.metal-48xl"
              "c8g.48xlarge"
              "m8gd.metal-48xl"
              "m8gd.48xlarge"
              "m8g.48xlarge"
              "r8gd.metal-48xl"
              "r8gd.48xlarge"
            ];
            instance_store = true;
            # New with each machine that needs it, and gone with it
            # (nixidae/nixidae#2462).
            store_volume = {
              size_gib = 300;
              iops = 16000;
              throughput = 1000;
              keep = false;
            };
            root_gib = 40;
            # It may read, write, list and delete below one prefix of the bucket.
            instance_profile = "pynixd-pool-cache-aws-arm-big";
          };
          # Chromium-sized x86_64 builders, in order of preference, for
          # testing Domicile's x86_64 build. An Intel vCPU is a hyperthread;
          # on AMD's 7a and 8a a vCPU is a core. So 384 Intel vCPUs and 192
          # AMD ones are both 192 cores. Granite Rapids (c8i, 3.9 GHz) and
          # Turin (m8a, 4.5 GHz) first, then Genoa (c7a/m7a), then 96 cores.
          # Spot in eu-north-1a on 2026-12-22, $/h: c8i.metal-96xl 1.93,
          # c8i.96xlarge 2.14, m8a.metal-48xl 1.66, m8a.48xlarge 2.04,
          # c8id 2.31, m8id 2.66, c7a.metal-48xl 1.79, m7a.metal-48xl 1.18,
          # c8i.metal-48xl 2.35 (0.96 in 1b). Left out: r8i/x8i (3-6 TiB of
          # memory), c7i/m7i/r7i (3.2 GHz, no cheaper). No store volume: a
          # test, not a daily builder.
          templates.spot-x86-big = {
            instance_types = [
              "c8i.metal-96xl"
              "c8i.96xlarge"
              "m8a.metal-48xl"
              "m8a.48xlarge"
              "c8id.metal-96xl"
              "c8id.96xlarge"
              "m8id.metal-96xl"
              "m8id.96xlarge"
              "c7a.metal-48xl"
              "c7a.48xlarge"
              "m7a.metal-48xl"
              "m7a.48xlarge"
              "c8i.metal-48xl"
              "c8i.48xlarge"
              "c8id.metal-48xl"
              "c8id.48xlarge"
            ];
            root_gib = 600;
            max_lifetime = 6 * 3600;
            installer_url = "https://claude-impure-cache-lab-86ad2d7b.s3.eu-north-1.amazonaws.com/installer/pynixd-x86_64-linux.tar.zst";
          };
          # The same machines with a disk of their own or a new volume, and
          # the bucket: the twin of spot-arm-big-s3.
          templates.spot-x86-big-s3 = {
            inherit (config.services.pynixd.settings.provisioning.ec2.templates.spot-x86-big)
              instance_types
              max_lifetime
              ;
            inherit (config.services.pynixd.settings.provisioning.ec2.templates.spot-arm-big-s3)
              instance_store
              store_volume
              root_gib
              instance_profile
              ;
          };
          # VM tests that need a quiet host (nixidae/nixidae#2360): 8 vCPU,
          # 64 GiB, an NVMe disk of its own, nested virtualization. Spot in
          # eu-north-1 on 2026-12-28, $/h: 0.085-0.097, 0.112-0.159,
          # 0.109-0.169.
          templates.spot-x86-kvm = {
            instance_types = [
              "i7i.2xlarge"
              "r8id.2xlarge"
              "i7ie.2xlarge"
            ];
            root_gib = 64;
            max_lifetime = 2 * 3600;
            bootstrap_deadline = 300;
            instance_store = true;
            nested_virtualization = true;
          };
        };
        # aarch64-darwin builders as NoMac Macs: an M5 Pro VM with 6 cores
        # and 8 GB, $0.90 an hour by the minute. One builds from start in
        # about 65 s (2026-11-19): ready 28 s, then a job installs pynixd.
        # It has no Hypervisor.framework, so it builds no Linux guest and
        # takes no `apple-virt` build.
        nomac = {
          api_key_file = config.sops.secrets.nomac-api-key.path;
          templates.mac = {
            # NoMac stops a Mac at either limit, so a dead dynhetz costs at
            # most this. The pool below ends an idle one far sooner.
            spend_cap_usd = 2;
            idle_timeout_seconds = 1800;
          };
        };
        pools =
          map
            (
              pool:
              pool
              // {
                features = [ "aws-spot" ];
                mandatory_features = [ "aws-spot" ];
                max_instances = 1;
                slots = 4;
                idle_seconds = 300;
                launch_timeout = 180;
              }
            )
            [
              {
                name = "aws-x86";
                template = "spot-x86";
                systems = [ "x86_64-linux" ];
              }
              {
                name = "aws-arm";
                template = "spot-arm";
                systems = [ "aarch64-linux" ];
              }
            ]
          ++ [
            # Only a client that names it (`pynixd-pool://aws-arm-big`)
            # builds here: the feature below is one no derivation asks for.
            {
              name = "aws-arm-big";
              template = "spot-arm-big";
              systems = [ "aarch64-linux" ];
              # `big-parallel`: Nix's default on the builder, which the
              # controller cannot see before one registers. Without it a
              # Chromium build with no builder up fails instead of launching.
              features = [
                "aws-spot-big"
                "big-parallel"
              ];
              mandatory_features = [ "aws-spot-big" ];
              max_instances = 1;
              # A build tree that outlives the build, for Domicile's
              # incremental engine builds (pynixd docs/design/impure-cache).
              derivation_plugins = [ { kind = "impure-cache"; } ];
              # The builder downloads a fixed-output input of 8 MiB or more
              # from upstream: dynhetz pushed Chromium's 11.3 GB of sources
              # at 9 MB/s (pynixd docs/design/fixed-input-fetch).
              fetch_fixed_inputs_from = 8388608;
              # The builder links a built output after the build answers, not
              # before: Domicile's 1.18M files took 94 s inline
              # (nixidae/nixidae#2203). The template's installer must know it.
              deferred_optimise = true;
              # One Chromium at a time gets every core.
              slots = 2;
              idle_seconds = 600;
              launch_timeout = 300;
            }
          ]
          # aws-arm-big and aws-x86-big with a bucket in place of the volume.
          # ./chromium-pool.nix sends Domicile's new recipe here. Both use one
          # place in the bucket: a key names its system, and Chromium's source
          # is the same for both.
          ++
            map
              (
                pool:
                pool
                // {
                  features = [
                    "aws-spot-big-s3"
                    "big-parallel"
                  ];
                  mandatory_features = [ "aws-spot-big-s3" ];
                  max_instances = 1;
                  derivation_plugins = [
                    {
                      kind = "impure-cache";
                      bucket = {
                        url = "s3://pynixd-pool-cache-5d1e7a90/aws-arm-big?region=eu-north-1";
                        # Chromium's source is about 1 GB. An engine is 0.3 GB.
                        publish_from = 500000000;
                        # What no cache has comes from here, over the internet: a
                        # new machine then finds it in the bucket.
                        inputs_from = 16000000;
                      };
                    }
                  ];
                  fetch_fixed_inputs_from = 8388608;
                  deferred_optimise = true;
                  slots = 2;
                  # It starts while the inputs of the build come (nixidae/nixidae#2458),
                  # and ends when nothing more waits for it (#2461).
                  launch_ahead_seconds = 900;
                  idle_seconds = 30;
                  idle_max_seconds = 30;
                  launch_timeout = 300;
                }
              )
              [
                {
                  name = "aws-arm-big-s3";
                  template = "spot-arm-big-s3";
                  systems = [ "aarch64-linux" ];
                }
                {
                  name = "aws-x86-big-s3";
                  template = "spot-x86-big-s3";
                  systems = [ "x86_64-linux" ];
                }
              ]
          ++ [
            # aws-arm-big's twin for x86_64-linux (`pynixd-pool://aws-x86-big`).
            {
              name = "aws-x86-big";
              template = "spot-x86-big";
              systems = [ "x86_64-linux" ];
              features = [
                "aws-spot-big"
                "big-parallel"
              ];
              mandatory_features = [ "aws-spot-big" ];
              max_instances = 1;
              derivation_plugins = [ { kind = "impure-cache"; } ];
              fetch_fixed_inputs_from = 8388608;
              deferred_optimise = true;
              slots = 2;
              idle_seconds = 600;
              launch_timeout = 300;
            }
            # A test asks for the feature `aws-spot-kvm`, which dynhetz does
            # not offer. One slot: a test there has the machine to itself.
            {
              name = "aws-x86-kvm";
              template = "spot-x86-kvm";
              systems = [ "x86_64-linux" ];
              features = [
                "aws-spot-kvm"
                "kvm"
                "nixos-test"
                "big-parallel"
                "uid-range"
              ];
              mandatory_features = [ "aws-spot-kvm" ];
              max_instances = 1;
              slots = 1;
              idle_seconds = 300;
              launch_timeout = 360;
            }
          ]
          ++ [
            {
              name = "nomac-darwin";
              provider = "nomac";
              template = "mac";
              systems = [ "aarch64-darwin" ];
              # As the AWS pools: only a build that asks for `nomac` launches
              # a Mac or runs on one, so no other agent's build spends money.
              features = [ "nomac" ];
              mandatory_features = [ "nomac" ];
              max_instances = 1;
              # 6 cores and 8 GB of memory.
              slots = 3;
              idle_seconds = 300;
              # A start can wait in NoMac's queue before the Mac boots.
              launch_timeout = 300;
            }
          ];
      };

      # HTTP binary cache for this machine's own daemons, first in their
      # substituter list (../default.nix). Localhost only: it serves
      # whatever the local store holds to anyone who asks, and only this
      # machine should ask. Misses race every upstream at once and stream
      # from the highest priority, so serial per-path Nix queries go
      # parallel here instead.
      http_host = "127.0.0.1";
      http_port = 8080;

      # The client listener: `ssh-ng://` to pynixd itself, as builder and
      # substituter. Public. Every key here is admin, what Nix's
      # `trusted-users` grants.
      ssh_host = "";
      ssh_port = 2234;
      ssh_host_key = "/var/lib/pynixd-ssh/ssh_host_ed25519_key";
      ssh_admin_keys = [
        "/etc/pynixd/clients/gha-builder.pub"
        "/etc/pynixd/clients/dynamist.pub"
        "/etc/pynixd/clients/hetztop.pub"
      ];
    };
  };
}
