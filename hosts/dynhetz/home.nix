{
  config,
  inputs,
  lib,
  osConfig,
  pkgs,
  ...
}:
{
  imports = [
    ../../home
    (inputs.aid.outPath + "/nix/home-manager.nix")
    (inputs.mailfs.outPath + "/nix/hm-module.nix")
    ./aid-web.nix
    ../../home/loadout.nix
    ./touchgate.nix
  ];

  # pyjj mirrors solid-kubernetes here (`pyjj.mirrors`), and this GitLab takes
  # git over HTTPS only. The file holds a project access token, made by hand,
  # that can push to that one project until 2027-12-30. Not `store`: it deletes
  # the token from its file after one refused request.
  programs.git.settings.credential."https://gitlab.sg1.dynamist.cloud".helper =
    "!f() { cat ${config.xdg.configHome}/sg1-gitlab/mirror.credential; }; f";

  # aid web and the CLI run from a dev profile: `devprofile deploy aid` builds
  # croshome's pkgs.aid against ~/Code/aid and restarts aid-web, with no
  # ai-rebuild. dex is pkgs.dex-oidc and stays pinned. See
  # ../../modules/home/devprofiles.nix. The daemon runs the checkout itself
  # (`services.aid.checkout` below), so a restart picks up its code.
  programs.devProfiles.profiles.aid = {
    package = pkgs.aid;
    units = [ "aid-web.service" ];
  };

  # The AI daemon, as a user service. Its agents would otherwise inherit
  # WAPTY_ID from whichever wrapped session a restart runs under; see
  # ../../modules/home/wrapty.nix.
  services.aid = {
    enable = true;
    package = config.programs.devProfiles.profiles.aid.shim;
    # The daemon runs this checkout's dev shell: `systemctl --user restart
    # aid` runs the code in it, uncommitted edits included.
    checkout = "${config.home.homeDirectory}/Code/aid";
    nixPackage = osConfig.nix.package;
    extraPackages = [
      pkgs.claude-agent-acp
      # prreview's builder.
      (import inputs.nixidae { inherit (pkgs.stdenv.hostPlatform) system; }).lanes.determinate.pynix-review
    ];
    # The SG1 vLLM server's share for this daemon (aid's slots).
    modelSlots."vllm.sg1.ch.se.eu.org" = 2;
    environment.WRAPTY_DISABLE = "1";
    # Chat plugin tokens and allowlists, and the model API keys, KEY=value lines.
    environmentFile = config.croshome.userSecrets.aid-env.path;
    # Plugin directories (agents, instructions, tools, skills, daemon tasks),
    # ahead of the bundled ones. Your own go in the first, listed so they win a
    # name over aid's examples, from the checkout the daemon runs.
    pluginsPath = [
      "${config.xdg.configHome}/aid/plugins"
      "${config.services.aid.checkout}/examples"
    ];
    # Sessions may name their own worker command; a command runs as the daemon
    # with the session's worker credentials. Needs the aid input at 8913f929+.
    allowWorkerCommand = true;
  };
  # pymux's Claude Code encourager (pyterm's pymux-ai), on the server Carl
  # attaches to here. It asks Claude Haiku whether an agent that stopped
  # could have gone on, and types the next step when it could. Its key is a
  # file the plugin reads at start, never the server's environment, which
  # every pane inherits: a Claude Code that finds ANTHROPIC_API_KEY bills the
  # API instead of the subscription.
  programs.pymux.plugins = [ (import inputs.pyterm { inherit pkgs; }).pymux-ai ];
  # mailfs on a throwaway Migadu demo account, for trying it in practice.
  # Not at its default ~/mail: that is the maildir ../../home/mail.nix syncs,
  # and a mount there would hide the real mail. The password file is outside
  # the store on purpose (mailfs types it as a string); for a demo account
  # it is not in sops.
  services.mailfs = {
    enable = true;
    mountPoint = "${config.home.homeDirectory}/mailfs";
    accounts.postspace = {
      user = "john.doe@postspace.net";
      imap.host = "imap.migadu.com";
      # 587 with STARTTLS, mailfs's default; Hetzner blocks 465 outbound.
      smtp.host = "smtp.migadu.com";
      passwordFile = "${config.home.homeDirectory}/.config/mailfs-secrets/postspace";
      sieve.enable = true;
    };
  };

  croshome.userSecrets = {
    aid-env.file = ../../secrets/sops/hosts/dynhetz.yaml;
    litellm-env.file = ../../secrets/sops/hosts/dynhetz.yaml;
    pymux-anthropic-key.file = ../../secrets/sops/hosts/dynhetz.yaml;
    # The same token pynixd uses (./pynixd.nix), for agents that query
    # SG1's traces as this user.
    victoriatraces-sg1-token.file = ../../secrets/sops/hosts/dynhetz.yaml;
    # AWS key of IAM user claude-builder-dev, for agents working on the EC2
    # builders: EC2 in eu-north-1 on resources tagged
    # pynixd-cloud-builder=true, and the lab bucket. Its policy denies
    # everything after 2027-02-24; renew with a new key and date then.
    # One file is both AWS config and credentials:
    # AWS_CONFIG_FILE=AWS_SHARED_CREDENTIALS_FILE=<path>, no AWS_PROFILE.
    aws-builder-dev.file = ../../secrets/sops/hosts/dynhetz.yaml;
  };
  xdg.configFile."pymux/anthropic-api-key".source =
    config.lib.file.mkOutOfStoreSymlink config.croshome.userSecrets.pymux-anthropic-key.path;

  # There is a NixOS underneath this one, so take its stateVersion rather than
  # keep a second copy that can drift from it.
  home.stateVersion = osConfig.system.stateVersion;

  home.packages = [
    pkgs.awscli2
    # Headless Windows test VMs (Newsec), driven over QMP like on
    # meetinghub. qemu_kvm: this host's arch only. quickemu: its quickget
    # and the unattended-install ISO it builds. xorriso: the setup ISO with
    # autounattend.xml that newsec's verktyg/winvm builds.
    pkgs.qemu_kvm
    pkgs.quickemu
    pkgs.xorriso
  ];

  # T3 Code, headless: `t3 serve` from pkgs/t3code, wrapped by loadout so the
  # `claude` profile is its `loadout` provider instance (../../home/loadout.nix
  # puts the same `t3` on PATH; `t3 pair` mints pairing tokens against this
  # server). Loopback only: the public face is https://t3.dh.lillecarl.com
  # behind the dex login (./gate.nix), and over WireGuard ./dev-proxy.nix
  # serves https://18789.dynhetz.lillecarl.com. The pairing URL is in
  # `journalctl --user -u t3code -f` on first start. Linger is on for this
  # user, so the service starts at boot with nobody logged in.
  systemd.user.services.t3code = lib.mkIf config.programs.loadout.profiles.claude.t3code.enable {
    Unit.Description = "T3 Code server (headless, built from source)";
    Service = {
      ExecStart = "${config.programs.loadout.profiles.claude.t3code.build.wrapper}/bin/t3 serve --port 18789 --host 127.0.0.1 --no-browser";
      # The agent's shell tools: a user unit's PATH holds only systemd's own.
      Environment = [
        "PATH=/etc/profiles/per-user/${config.home.username}/bin:/run/current-system/sw/bin"
      ];
      Restart = "always";
      RestartSec = "2";
    };
    Install.WantedBy = [ "default.target" ];
  };

  # LiteLLM proxy: one OpenAI-style endpoint on loopback :4000 in front of
  # the OpenCode subscriptions, so every agent CLI speaks the same API.
  # Models come from the file below (edit it to add more); keys come from
  # the environment, never the store: litellm-env in
  # ../../secrets/sops/hosts/dynhetz.yaml is this service's EnvironmentFile.
  # Lists with: curl -H "Authorization: Bearer $LITELLM_MASTER_KEY"
  # localhost:4000/v1/models (key in the decrypted env file).
  systemd.user.services.litellm = {
    Unit.Description = "LiteLLM proxy (OpenCode Zen + Go on loopback)";
    Service = {
      ExecStart = "${pkgs.litellm}/bin/litellm --config ${
        config.xdg.configFile."litellm/config.yaml".source
      } --host 127.0.0.1 --port 4000";
      EnvironmentFile = config.croshome.userSecrets.litellm-env.path;
      Restart = "always";
      RestartSec = "2";
    };
    Install.WantedBy = [ "default.target" ];
  };
  xdg.configFile."litellm/config.yaml".text = ''
    model_list:
      - model_name: kimi-k3
        litellm_params:
          model: openai/kimi-k3
          api_base: https://opencode.ai/inference/v1
          api_key: os.environ/OPENCODE_ZEN_API_KEY
      - model_name: mimo-v2.6-pro
        litellm_params:
          model: openai/mimo-v2.6-pro
          api_base: https://opencode.ai/inference/go/v1
          api_key: os.environ/OPENCODE_GO_API_KEY
          # Go routes on this, not the key: one stable id per
          # conversation. The proxy has no conversations, so one id
          # for the whole proxy (see opencode.ai/docs/go, "Where can
          # I use it"). Not a secret, only affinity.
          extra_headers:
            x-opencode-session: 5c310b3d-1693-4ad7-99d2-eab7bb6b206c
      - model_name: muse-spark-1.3-contributor
        litellm_params:
          # Responses API only (chat/completions answers "does not support
          # this protocol"). No responses/ prefix on the model: a prefix
          # leaks into the upstream model id and Go answers "Model is
          # unavailable". model_info mode below selects the handler.
          model: openai/muse-spark-1.3-contributor
          api_base: https://opencode.ai/inference/go/v1
          api_key: os.environ/OPENCODE_GO_API_KEY
          extra_headers:
            x-opencode-session: 5c310b3d-1693-4ad7-99d2-eab7bb6b206c
        model_info:
          mode: responses
      - model_name: deepseek-v4.1-flash
        litellm_params:
          # Native Anthropic: Go serves this model on /messages, so no
          # translation touches tools. api_base names the full path
          # because LITELLM_ANTHROPIC_DISABLE_URL_SUFFIX (in the env
          # file) stops litellm appending /v1/messages itself.
          model: anthropic/deepseek-v4.1-flash
          api_base: https://opencode.ai/inference/go/v1/messages
          api_key: os.environ/OPENCODE_GO_API_KEY
          extra_headers:
            x-opencode-session: 5c310b3d-1693-4ad7-99d2-eab7bb6b206c
    general_settings:
      master_key: os.environ/LITELLM_MASTER_KEY
  '';
  # The proxy reads the file above once at startup: after changing it,
  # rebuild and then `systemctl --user restart litellm` to pick it up.

  # Spotify playback and control in a terminal. Scoped to this host rather
  # than shared: it plays through this machine's system-wide PipeWire.
  programs.spotify-player = {
    enable = true;
    settings = {
      # From an app at https://developer.spotify.com/dashboard (redirect URI
      # http://127.0.0.1:8989/login). Uncomment and rebuild once it exists;
      # without it `spotify_player` refuses to start.
      # client_id = "...";
      # No `theme` here: catppuccin (../../home/default.nix) already themes
      # this program, and a second definition conflicts with it.
      device = {
        name = "dynhetz";
      };
    };
  };

  # See ../../modules/home/agent-machine.nix -- the machine section every harness
  # reads. Only the values that differ per machine live here.
  programs.agentMachine = {
    hostName = "dynhetz";
    cloneDir = "~/Code";
  };
}
