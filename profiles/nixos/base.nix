# What every NixOS host here shares: the lillecarl account, the home-manager
# wiring, the Nix setup and the base services. A host imports this and adds
# its hardware, networking and anything it alone runs.
#
# Substituters and their keys stay in each host: NixOS adds cache.nixos.org
# at a priority this file cannot sit beside without reordering nix.conf.
#
# List-valued settings a host also extends are `lib.mkBefore`. Definitions
# concatenate in module order, and this file's land after the importing
# host's own, so without it a host's extra entries would come first.
{
  pkgs,
  lib,
  inputs,
  homeArgs,
  ...
}:
{
  imports = [
    inputs.disko.nixosModules.disko
    inputs.home-manager.nixosModules.home-manager
    ../../modules/nixos
    ./podman.nix
    ./ollama.nix
    ./ttyd.nix
    ./terminfo.nix
  ];

  croshome.secrets.enable = true;

  programs.fish.enable = true;
  users.users.lillecarl = {
    hashedPassword = "$y$j9T$U4zBBS9RMV9YMttHauO8k0$V.KT/P/AdBTXXT8f6p9EIlCsZV5UnaPDgEVtUvUJU3C";
    isNormalUser = true;
    openssh.authorizedKeys.keyFiles = [ ../../lillecarl.pub ];
    shell = pkgs.fish;
  };
  home-manager = {
    useGlobalPkgs = true;
    extraSpecialArgs = homeArgs;
    # Move aside any unmanaged file home-manager is about to replace,
    # instead of failing activation on it. The collision this covers:
    # anything that writes ~/.config/user-dirs.dirs before home-manager
    # links its own managed copy on the same switch.
    backupFileExtension = "hm-backup";
  };

  boot.kernelPackages = pkgs.linuxPackages_latest;
  # Support building crossPlatform with QEMU
  boot.binfmt.emulatedSystems = [
    {
      "x86_64-linux" = "aarch64-linux";
      "aarch64-linux" = "x86_64-linux";
    }
    .${pkgs.stdenv.hostPlatform.system}
  ];
  time.timeZone = "Europe/Stockholm";

  # English, with Swedish formats: 24-hour time, ISO dates, metric, A4.
  # en_SE (like en_DK) writes numbers 1 234,5, which breaks bash's printf
  # '%f' and CSV tools, so numbers are en_GB's 1,234.5. Chromium has no
  # en-SE and falls back to en-GB.
  i18n.defaultLocale = "en_SE.UTF-8";
  i18n.extraLocaleSettings.LC_NUMERIC = "en_GB.UTF-8";
  # libX11 has no Compose table for en_SE.UTF-8, so xkbcommon clients (kitty,
  # foot) get none and dead keys type nothing: ´ then e gives no é.
  # sv_SE's ctype is the same UTF-8.
  i18n.extraLocaleSettings.LC_CTYPE = "sv_SE.UTF-8";
  # Terminfo packages for terminals we're using
  environment.systemPackages = with pkgs.pkgsBuildBuild; [
    foot.terminfo
  ];
  # reference catppuccin whiskers so it doesn't get garbage collected every time you collect garbage.
  environment.etc.catppucin-whiskers.source =
    inputs.catppuccin.packages.${pkgs.stdenv.hostPlatform.system}.whiskers;
  environment.etc.nixpkgs.source = inputs.nixpkgs.outPath;
  programs.bash.shellInit = lib.mkBefore ''
    if [ -n "$CLAUDECODE" ]; then
      eval "$(DIRENV_LOG_FORMAT= ${lib.getExe pkgs.direnv} hook bash)"
      unset HTTPS_PROXY
    fi
  '';
  nix = {
    settings = {
      trusted-users = [ "lillecarl" ];
      # dynhetz signs what it builds (hosts/dynhetz/nix-signing.nix).
      extra-trusted-public-keys = [ "dynhetz-1:vnbFXuZIZYw3zqwP5X/pcxw91qdtoKKov3wO8SQ7v0c=" ];
      experimental-features = lib.mkBefore [
        "nix-command"
        "flakes"
        "read-only-local-store"
        "ca-derivations"
        "dynamic-derivations"
        "recursive-nix"
        "configurable-impure-env"
      ];
      sandbox = "relaxed";
    };
    nixPath = lib.mkBefore [
      "nixpkgs=/etc/nixpkgs"
    ];
    registry = {
      nixpkgs.flake = inputs.nixpkgs;
      n.flake = inputs.nixpkgs;
    };
  };

  services.btrfs.autoScrub = {
    enable = true;
    interval = "monthly";
  };
  # Weekly discard: btrfs mounts without discard=async, so nothing trims
  # until this runs.
  services.fstrim.enable = true;

  # Firmware updates from LVFS: `fwupdmgr get-updates`, then `fwupdmgr update`.
  # The stable lvfs remote ships enabled, and fwupd-refresh.timer fetches its
  # metadata. Nothing installs by itself.
  services.fwupd.enable = true;

  programs.mosh = {
    enable = true;
    openFirewall = true;
  };
  # Ban hammer with a light touch: ten failures in ten minutes earns ten
  # minutes offline. A typo costs a coffee break, not an afternoon, and
  # localhost never counts. The default sshd jail applies; the module
  # raises sshd LogLevel to VERBOSE itself so failures are observable.
  services.fail2ban = {
    enable = true;
    maxretry = 10;
    bantime = "10m";
    ignoreIP = [ "127.0.0.1/8" ];
  };
  services.openssh = {
    enable = true;
    openFirewall = true;
  };
}
