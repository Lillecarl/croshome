{
  config,
  lib,
  pkgs,
  inputs,
  platform,
  ...
}:
{
  # Everything below this line is shared by all three machines. What only one
  # kind of machine can do lives in ./darwin or ./linux, and what only one
  # machine does lives in ../hosts/<host>/home.nix.
  #
  # The two platform directories are chosen from `platform`, a specialArg that
  # the repo root derives from the system string with `lib.systems.elaborate`.
  # It has to come from outside: `imports` is resolved before `config` exists,
  # so reading `pkgs.stdenv.hostPlatform` here would ask the module system to
  # decide which modules define `pkgs` by first reading `pkgs`.
  imports = [
    inputs.catppuccin.homeModules.catppuccin
    ../modules/home/agent-machine.nix
    ../modules/home/agent-python.nix
    ../modules/home/devprofiles.nix
    ./agent-python.nix
    ./ai-keys.nix
    ./hcloud.nix
    ./twilio.nix
    ./elks.nix
    ./agents.nix
    ./ask.nix
    ../modules/home/claude-code.nix
    ../modules/home/claude-md.nix
    ../modules/home/codex-md.nix
    ./fish.nix
    ./fonts.nix
    ./git-bug.nix
    ./github.nix
    ./gpg.nix
    ./helix.nix
    ./heycarl-mcp.nix
    ./k9s.nix
    ./kagi-mcp.nix
    ./llm-api-key.nix
    ./mail.nix
    ../modules/home/merged-file.nix
    ../modules/home/remapper.nix
    ../modules/home/teamclaude.nix
    ../modules/home/user-secrets.nix
    ./domicile-mcp.nix
    ./opencode.nix
    ./packages.nix
    ./pyedit-mcp.nix
    ./pymux.nix
    ./pymux-mcp.nix
    ./sieve.nix
    ./tmux.nix
    ./vcs.nix
    ./vivarium.nix
    ../modules/home/wrapty.nix
    ./yazi.nix
  ]
  ++ lib.optional platform.isDarwin ./darwin
  ++ lib.optional platform.isLinux ./linux;

  # `enable` is about to stop meaning "theme every port that is enabled" and
  # become a global on/off, with `autoEnable` carrying the old sense. Stating
  # both keeps today's behaviour through that change instead of inheriting
  # whichever default lands.
  catppuccin.enable = true;
  catppuccin.autoEnable = true;

  # catppuccin's glamour port sets only GLAMOUR_STYLE. glab 1.114 still reads
  # it but warns on every call. gh and glow read GLAMOUR_STYLE, so both stay.
  home.sessionVariables.GLAB_GLAMOUR_STYLE = lib.mkIf (
    config.catppuccin.enable && config.catppuccin.glamour.enable
  ) config.home.sessionVariables.GLAMOUR_STYLE;

  programs.home-manager.enable = true;

  # The agent harness modules in ../modules/home. Each host's home.nix sets
  # only what differs per machine: agentMachine's hostName and cloneDir.
  programs.wrapty.enable = lib.mkDefault true;
  programs.agentMachine.enable = true;
  programs.claudeInstructions.enable = true;
  programs.codexInstructions.enable = true;

  # Exports XDG_{CONFIG,CACHE,DATA,STATE}_HOME as session variables. macOS has
  # no XDG layout of its own, and this config expects one on every machine.
  xdg.enable = true;

  # Declarative user directories, Projects included (xdg-user-dirs 0.20
  # enables it by default upstream). createDirectories covers logins where no
  # desktop session runs xdg-user-dirs-update.
  xdg.userDirs = {
    enable = true;
    createDirectories = true;
    # Stated rather than left to stateVersion: true on the NixOS hosts
    # (25.11), false on the MacBook (26.11), and the difference is silent.
    # The module prefers `xdg-user-dir`, but nothing here is ready to drop
    # the variables, so keep exporting them everywhere alike.
    setSessionVariables = true;
  };

  programs.direnv = {
    enable = true;
    nix-direnv.enable = true;
  };

  # The module rather than the bare package: it is what catppuccin themes, and
  # `bat` with the default theme is unreadable on this background.
  programs.bat.enable = true;
  programs.fd.enable = true;
  programs.htop.enable = true;
  programs.jq.enable = true;
  programs.lsd = {
    enable = true;
    enableFishIntegration = true;
  };
  programs.ripgrep.enable = true;

  programs.k9s.enable = true;
  programs.kubecolor.enable = true;
  programs.kubeswitch = {
    enable = true;
    enableFishIntegration = true;
  };

  programs.ssh = {
    enable = true;
    enableDefaultConfig = false;
    # An attribute name that is not already a `Host`/`Match` line becomes
    # `Host <name>`, and the block takes OpenSSH directive names directly.
    settings."*" = {
      WarnWeakCrypto = "no";

      # Notice a dead link in about 30 seconds, not in minutes.
      #
      # ServerAlive* is the check that does the work. It runs inside the ssh
      # connection, so it is encrypted and nothing on the path can forge an
      # answer. The client sends a request every 10 seconds and gives up
      # after 3 with no reply. Without it a session on a link that died sits
      # there until the kernel TCP timeout, which is minutes.
      #
      # TCPKeepAlive is the kernel's own check, below ssh. Its timing comes
      # from the OS and starts at about two hours, so it is far too slow to
      # be the one that notices. It still ends a connection whose peer sent
      # a reset, so it stays on. `enableDefaultConfig = false` means this
      # block is the whole policy, so it says so rather than relying on the
      # OpenSSH default.
      ServerAliveInterval = 10;
      ServerAliveCountMax = 3;
      TCPKeepAlive = true;
    };

    # dynhetz's initrd and its real system both listen on :22 at this one
    # IP, each with its own host key (../../hosts/dynhetz/initrd-ssh.nix).
    # OpenSSH's UpdateHostKeys ("self-healing known_hosts") fetches
    # whichever one just answered and prunes known_hosts entries that
    # don't match it, so connecting to one kept silently evicting the
    # other's pinned key -- every switch between them looked like the host
    # key had changed. Off here so both stay pinned.
    settings."37.27.129.237" = {
      UpdateHostKeys = "no";
    };


    # `ssh shitbox` and the rest straight over the backbone
    # (../modules/backbone-hosts.nix). The macbook resolves `*.bb.internal`
    # but no bare names, hence HostName. pymux's asyncssh reads these too.
    # Host keys: the system known_hosts. A host with a shorter path overrides.
    settings.dynhetz.HostName = lib.mkDefault "dynhetz.bb.internal";
    settings.hetztop.HostName = lib.mkDefault "hetztop.bb.internal";
    settings.shitbox.HostName = lib.mkDefault "shitbox.bb.internal";
    settings.macbook.HostName = lib.mkDefault "macbook.bb.internal";
  };
}
