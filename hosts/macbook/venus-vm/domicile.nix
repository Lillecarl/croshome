# The domicile session: shitbox's desktop, without what its hardware needs.
#
# domicile itself is an aarch64 build that already exists. Evaluating
# domicile's own `domicile-aarch64` here would name a different derivation and
# rebuild Chromium. `storePath` takes the finished output by path and
# evaluates nothing. `builtins.fetchClosure` would also fetch it, but it reads
# only http(s) caches, and shitbox holds the build behind ssh:
#
#   nix copy --from ssh-ng://shitbox --no-check-sigs <storePath below>
#
# The shell is ./domicile-svelte, built from domicile-svelte at 08222b07 with
# the SDK of the engine's own commit (`domicile --version`). A newer shell
# needs a newer engine: its build fails on what the SDK lacks.
{ domicileModule, croshome }:
{
  lib,
  pkgs,
  ...
}:
let
  path = /nix/store/32vjydpg9933kwrx4817dy0krdyn76g8-domicile-aarch64-unknown-linux-gnu-0.0.0;
  package = lib.toDerivation (builtins.storePath path) // {
    version = "0.0.0";
    providedSessions = [ "domicile" ];
    meta.mainProgram = "domicile";
  };
  inherit (croshome) inputs;

  domicileSvelte = pkgs.fetchFromGitHub {
    owner = "Lillecarl";
    repo = "domicile-svelte";
    rev = "08222b07fc453ca21b9697dd82867b9fa45fae31";
    hash = "sha256-fQUsWKuMQN+ITX2zm4uDQCVZRs+iCMwI8OhIwIorSIs=";
  };
in
{
  imports = [
    # The module's own package default is never forced, so its argument is empty.
    (import domicileModule { domicilePackages = { }; })
    inputs.home-manager.nixosModules.home-manager
    ../../../modules/nixos/domicile-widevine.nix
    ../../shitbox/metrics.nix
  ];

  config = {
    nixpkgs = {
      config.allowUnfree = true;
      overlays = [ (import ../../../pkgs inputs) ];
    };

    programs.domicile = {
      enable = true;
      inherit package;
      miracast = false;
    };
    programs.domicile-widevine.enable = true;

    # A fish login shell, for the environment a console login gets.
    macdesk.session = "${pkgs.writeTextFile {
      name = "domicile-session";
      executable = true;
      text = ''
        #!${lib.getExe pkgs.fish} --login
        # zink, not virgl: Chromium's ANGLE refuses ES 3.0 on virgl here and the
        # desk falls back to software. Its own Vulkan backend refuses it too.
        set -gx MESA_LOADER_DRIVER_OVERRIDE zink
        set -gx DOMICILE_ENGINE_ARGS --enable-blink-features=MiddleClickAutoscroll
        exec ${lib.getExe package} ${./domicile-svelte}/shell.js
      '';
    }}";
    # The session reads its configuration from the home.
    systemd.services.greetd = {
      wants = [ "home-manager-lillecarl.service" ];
      after = [ "home-manager-lillecarl.service" ];
    };

    programs.fish.enable = true;
    users.users.lillecarl = {
      shell = pkgs.fish;
      # The other hosts' password (../../../profiles/nixos/base.nix): without
      # one, a locked desk cannot be unlocked.
      hashedPassword = "$y$j9T$U4zBBS9RMV9YMttHauO8k0$V.KT/P/AdBTXXT8f6p9EIlCsZV5UnaPDgEVtUvUJU3C";
      extraGroups = [
        "domicile"
        "networkmanager"
      ];
    };

    time.timeZone = "Europe/Stockholm";
    # As in ../../../profiles/nixos/base.nix, which has the reasons.
    i18n = {
      defaultLocale = "en_SE.UTF-8";
      extraLocaleSettings = {
        LC_NUMERIC = "en_GB.UTF-8";
        LC_CTYPE = "sv_SE.UTF-8";
      };
    };

    # What the shell's panels and the portal talk to.
    networking.networkmanager.enable = true;
    xdg.portal.enable = true;
    security.polkit.enable = true;
    programs.dconf.enable = true;
    services = {
      gnome.gnome-keyring.enable = true;
      udisks2.enable = true;
      speechd.enable = false;
    };

    home-manager = {
      useGlobalPkgs = true;
      useUserPackages = true;
      extraSpecialArgs = croshome.homeArgsFor "aarch64-linux";
      users.lillecarl = {
        imports = [
          inputs.catppuccin.homeModules.catppuccin
          ../../../home/fonts.nix
          ../../../home/linux/domicile
          ../../../home/linux/fonts.nix
          ../../../home/linux/foot.nix
          ../../../home/linux/gtk.nix
          ../../../home/linux/kitty.nix
        ];

        home.stateVersion = "26.11";
        xdg.enable = true;
        catppuccin.enable = true;
        catppuccin.autoEnable = true;

        programs.fish.enable = true;
        programs.starship.enable = true;
        programs.zoxide.enable = true;
        home.packages = [
          pkgs.wl-clipboard
          pkgs.pavucontrol
        ];

        domicile = {
          extraExtensions.pagekeys = "${domicileSvelte}/extensions/pagekeys";
          # No idle lock or blanking: macOS does both for the whole Mac.
          settings.output.profiles = [
            {
              name = "macbook";
              displays = [
                {
                  # A Retina panel. Domicile lights a display at scale 1
                  # unless told.
                  display = "Virtual-1";
                  scale = 2;
                }
              ];
            }
          ];
        };
      };
    };
  };
}
