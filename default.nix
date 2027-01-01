let
  inputs =
    (
      let
        lockAttrs = builtins.fromJSON (builtins.readFile ./flake.lock);

        # Look the node up through the root's own input map rather than by the
        # name `flake-compatish`. A lock file names nodes uniquely, so as soon
        # as another input depends on flake-compatish too, the two get
        # `flake-compatish` and `flake-compatish_2` and which one is ours is
        # not decided by the name. Reading the name directly silently pinned
        # this to whichever revision the *other* input wanted.
        nodeName = lockAttrs.nodes.${lockAttrs.root}.inputs.flake-compatish;
        flake-compatish = import (fetchTree lockAttrs.nodes.${nodeName}.locked);
      in
      flake-compatish {
        source = ./.;

        # Point an input at a checkout next door in ./overrides.nix, NOT here.
        # flake-compatish reads that file next to `source` on its own, it is
        # gitignored, and a value in it beats anything passed to this argument
        # -- so every machine states its own development paths and none of them
        # reach the repository.
        #
        # That file is also the only place where a path may be absent: an
        # override naming a path that is not there falls back to the lockfile
        # rather than failing, which is what makes one gitignored file per
        # machine work. It is read in impure evaluation only, so a pure
        # `nix build` of this repo ignores it.
        #
        # `self` stays here because it is not machine-local. Without it
        # flake-compatish copies this whole tree into the store on every
        # evaluation to answer `self`; naming the path uses the working copy
        # directly. A fresh clone with no ./overrides.nix still gets that.
        overrides = {
          self = ./.;
        };
      }
    ).inputs;
in
rec {
  inherit inputs;

  lib = inputs.nixpkgs.lib;

  # One package set per system, defined once. Every host below hands its own
  # set to `nixpkgs.pkgs`, so a configuration and the `pkgs` attribute of this
  # file are the same instantiation rather than two that happen to agree.
  #
  # This is also what gives the standalone home-manager configuration the
  # overlay: passing `pkgs` to `homeManagerConfiguration` makes it ignore the
  # `nixpkgs.*` options, so an overlay stated there would silently do nothing.
  #
  # `./pkgs` takes `inputs` before `final: prev:`: packages there build from
  # `flake = false` source trees.
  pkgsFor =
    system:
    import inputs.nixpkgs {
      inherit system;
      config.allowUnfree = true;
      overlays = [ (import ./pkgs inputs) ];
    };

  # `imports` is resolved before `config` exists. A module list chosen from
  # `pkgs` therefore makes the module system recurse: `pkgs` is itself an
  # option, and reading it decides which modules define it.
  #
  # `lib.systems.elaborate` answers isDarwin/isLinux from the system string
  # alone. That makes it safe to pass as a specialArg, and a specialArg is
  # available in `imports` -- which is what lets ./home pick ./home/darwin or
  # ./home/linux without a fixed point.
  platformFor = system: lib.systems.elaborate system;

  # The same names on all three hosts, so a shared home module reads one set of
  # arguments no matter which evaluation pulled it in.
  #
  # `homeArgs` is the subset home-manager gets. It deliberately leaves out
  # `pkgs`: an extraSpecialArg overrides `_module.args.pkgs`, which is the very
  # thing `useGlobalPkgs` and the standalone `pkgs` argument are there to set.
  homeArgsFor = system: {
    inherit inputs system;
    platform = platformFor system;
    self = ./.;
    selfStr = toString ./.;
  };

  specialArgsFor = system: homeArgsFor system // { homeArgs = homeArgsFor system; };

  # Hands a configuration the package set from `pkgsFor`, so a host and the
  # `pkgs` attribute of this file are one instantiation rather than two that
  # happen to agree.
  #
  # A module and not a specialArg: `specialArgs.pkgs` shadows the option
  # instead of setting it, and NixOS then warns that `nixpkgs.config` and
  # `nixpkgs.overlays` are being ignored -- which is true, and is why they are
  # stated in `pkgsFor` rather than in a module.
  pkgsModule = system: { nixpkgs.pkgs = pkgsFor system; };

  # `builtins.currentSystem` is absent under pure evaluation, and `or` is what
  # turns that from a confusing failure deep in nixpkgs into this message.
  currentSystem =
    builtins.currentSystem
      or (throw "no system: pass `system` explicitly, `builtins.currentSystem` is unavailable here");

  pkgs = pkgsFor currentSystem;

  macbook = macbookSystem { };
  macbookSystem =
    {
      system ? currentSystem,
    }:
    inputs.nix-darwin.lib.darwinSystem {
      specialArgs = specialArgsFor system;
      modules = [
        ./hosts/macbook
        (pkgsModule system)
      ];
    };

  hetztop = hetztopSystem { };
  hetztopx = hetztopSystem { system = "x86_64-linux"; };
  dynhetz = dynhetzSystem { };
  dynhetzx = dynhetzSystem { system = "x86_64-linux"; };
  dynhetzSystem =
    {
      system ? currentSystem,
    }:
    inputs.nixpkgs.lib.nixosSystem {
      inherit system;
      specialArgs = specialArgsFor system;
      modules = [
        ./hosts/dynhetz
        (pkgsModule system)
      ];
    };
  hetztopSystem =
    {
      system ? currentSystem,
    }:
    inputs.nixpkgs.lib.nixosSystem {
      inherit system;
      specialArgs = specialArgsFor system;
      modules = [
        ./hosts/hetztop
        (pkgsModule system)
      ];
    };

  # The desktop. x86_64-linux only, so no system argument.
  shitbox = inputs.nixpkgs.lib.nixosSystem {
    system = "x86_64-linux";
    specialArgs = specialArgsFor "x86_64-linux";
    modules = [
      ./hosts/shitbox
      (pkgsModule "x86_64-linux")
    ];
  };

  # The Fairphone 4. Not `nixosSystem`: Mobile NixOS evaluates through its own
  # entry point and nixpkgs pin. hosts/fp4/flashing.md has the build commands.
  fp4 = import "${inputs.mobile-nixos}/lib/eval-with-configuration.nix" {
    device = "fairphone-fp4";
    system = "aarch64-linux";
    configuration = [
      (import "${inputs.mobile-nixos}/examples/common-configuration.nix")
      ./hosts/fp4
      (import ./hosts/fp4/domicile.nix {
        inherit (inputs) domicile;
        words = fp4-words;
      })
      (import ./hosts/fp4/waydroid-gralloc.nix { gralloc = fp4-minigbm.vendor; })
      (import ./hosts/fp4/waydroid-camera-hal.nix { cameraHal = fp4-camera-hal; })
      (import ./hosts/fp4/waydroid-keyboard.nix {
        hwcomposer = fp4-hwcomposer;
        keyboard = fp4-keyboard;
      })
    ];
  };

  # x86_64-linux by default: the host this ISO boots is never the one
  # evaluating it. `installerSystem { system = "aarch64-linux"; }` for ARM.
  installer = (installerSystem { }).config.system.build.isoImage;
  installerSystem =
    {
      system ? "x86_64-linux",
    }:
    inputs.nixpkgs.lib.nixosSystem {
      inherit system;
      modules = [ ./hosts/installer ];
    };

  # ChromeOS runs home-manager on its own: there is no NixOS underneath to hang
  # it off, so this is the standalone entry point rather than a system.
  cros = crosHome { };
  crosHome =
    {
      system ? currentSystem,
    }:
    inputs.home-manager.lib.homeManagerConfiguration {
      pkgs = pkgsFor system;
      extraSpecialArgs = homeArgsFor system;
      modules = [ ./hosts/cros/home.nix ];
    };

  # dynhetz's Kubernetes cluster, as manifests. Deliberately not a NixOS
  # module and not reachable from `dynhetz`: see ./kube/default.nix for why
  # applying is its own step rather than part of activation.
  #
  #   nix run --file . cluster.deploymentScript
  #   nix run --file . cluster.validationScript
  #   nix build --file . cluster.manifestYAMLFile
  cluster = clusterFor currentSystem;
  clusterFor =
    system:
    import ./kube {
      inherit inputs;
      pkgs = pkgsFor system;
    };

  # x86_64-linux only, as AOSP 13's build tools are.
  fp4-aosp = pkgs.callPackage ./hosts/fp4/aosp { };
  fp4-minigbm = import ./hosts/fp4/minigbm {
    inherit pkgs;
    aosp = fp4-aosp;
  };
  fp4-camera-hal = pkgs.callPackage ./hosts/fp4/waydroid-camera-hal { aosp = fp4-aosp; };
  fp4-hwcomposer = pkgs.callPackage ./hosts/fp4/waydroid-hwcomposer {
    aosp = fp4-aosp;
    minigbm = fp4-minigbm;
    patches = [
      ./hosts/fp4/waydroid-hwcomposer/text-input.patch
      ./hosts/fp4/waydroid-hwcomposer/window-queue.patch
      ./hosts/fp4/waydroid-hwcomposer/focus-sync.patch
    ];
  };
  fp4-keyboard = pkgs.callPackage ./hosts/fp4/waydroid-keyboard { aosp = fp4-aosp; };
  fp4-words = import ./hosts/fp4/pkgs/next-words { inherit (pkgs) lib fetchurl runCommand python3; };

  # Guests on nixidae's own nixpkgs, not this configuration's: vivarium's
  # guest modules set boot.initrd.systemd.enable, which this nixpkgs rejects.
  tests = import ./tests {
    inherit inputs;
    inherit ((import inputs.nixidae { system = currentSystem; }).vivarium.lib) mkTest;
    waydroid = {
      hwcomposer = fp4-hwcomposer.override { arch = "x86_64"; };
      keyboard = fp4-keyboard;
    };
  };

  hetztop-options = lib.pipe (pkgs.lib.optionAttrSetToDocList hetztop.options) [
    (lib.filter (v: v.visible && !v.internal))
    (lib.foldl' (
      acc: opt:
      lib.recursiveUpdate acc (
        lib.setAttrByPath opt.loc {
          description = opt.description or "";
          example = opt.example.text or opt.example or "";
          type = opt.type or "";
        }
      )
    ) { })
  ];

  oc = hetztop.config;
  hc = oc.home-manager.users.lillecarl;
}
