{
  inputs = {
    flake-compatish.url = "github:lillecarl/flake-compatish";
    # `nixpkgs-unstable`, and not `nixos-unstable`. pynix and easykubenix
    # both track that branch, and this configuration builds both from source
    # through the `nixidae` umbrella below, with this same package set.
    #
    # The two channels never publish the same revision. So a `nixos-unstable`
    # pin here means a second Python closure, and pynix builds huggorm's
    # bindings against it, which is a large one to build twice.
    #
    # The lock holds the release the repositories share. `nix flake update`
    # moves it to the head of the channel, so re-check the umbrella after an
    # update.
    nixpkgs.url = "https://channels.nixos.org/nixpkgs-unstable/nixexprs.tar.xz";
    home-manager = {
      url = "github:nix-community/home-manager/master";
      inputs.nixpkgs.follows = "nixpkgs";
    };
    catppuccin = {
      url = "github:catppuccin/nix";
      inputs.nixpkgs.follows = "nixpkgs";
    };
    nix-darwin = {
      url = "github:nix-darwin/nix-darwin";
      inputs.nixpkgs.follows = "nixpkgs";
    };
    # Only ./hosts/macbook/linux-builder.nix reads this, and it deliberately
    # does not follow nixpkgs. Hydra (the official build farm) builds
    # darwin.linux-builder for the release channels and not for unstable, so
    # taking the VM from unstable leaves 21 aarch64-linux derivations that
    # nothing has built and that a Mac cannot build -- which is the exact
    # bootstrap the builder exists to break.
    #
    # Dormant while the fallback stays off: the import sits behind a lazy
    # binding forced only by nix.linux-builder.package, so nothing fetches
    # this source or instantiates the package set until the builder is
    # revived. Keeping the pin costs nothing.
    nixpkgs-stable.url = "https://channels.nixos.org/nixos-25.11/nixexprs.tar.xz";
    disko = {
      url = "github:nix-community/disko";
      inputs.nixpkgs.follows = "nixpkgs";
    };
    # shitbox's desktop, and fp4's cross-built session. Our fork's octopus:
    # upstream main plus our lanes, the local engine build among them.
    # Follows nixpkgs:
    # the compositor and engine load /run/opengl-driver with domicile's own
    # glibc, and its pinned nixpkgs (Sep 2026) fails its module's driver
    # check against ours. So it builds locally, not from its cache.
    domicile = {
      # octopus-507d-arm: 507d6257 plus the aarch64 `platforms` fix, which the
      # octopus tip lacks. Back to `octopus` once the fix is in it.
      url = "github:Lillecarl/domicile/8894b759b756ace5353077dbf7d93a1dd44808fb";
      inputs.nixpkgs.follows = "nixpkgs";
    };
    llm-agents = {
      url = "github:numtide/llm-agents.nix";
      # Follows nixpkgs. This needs the installAgentSkills helper (nixpkgs
      # late Sep 2026, for agent-slack); a nixpkgs pin older than that fails
      # every llm-agents package at evaluation. The pin carries it, verified
      # by `hasAttr installAgentSkills` before restoring the follows.
      inputs.nixpkgs.follows = "nixpkgs";
    };
    crane.url = "github:ipetkov/crane";
    bun2nix = {
      url = "github:nix-community/bun2nix/staging-2.1.0";
      inputs.nixpkgs.follows = "nixpkgs";
    };
    acpcli = {
      url = "github:lillecarl/acpcli";
      inputs.nixpkgs.follows = "nixpkgs";
      inputs.flake-compatish.follows = "flake-compatish";
      inputs.pyproject-nix.follows = "pyproject-nix";
    };
    # The `nix-packaging` branch: develop at 49fac452 plus packaging fixes.
    # develop has since replaced the `{ pkgs }: { phabfive }` entry point
    # this configuration calls, so it cannot follow develop until it takes
    # that entry point back.
    #
    # A source tree, and not a flake. Its `default.nix` takes `pkgs`, so this
    # configuration's package set builds it and no second nixpkgs is
    # instantiated. Its own flake exists to wrap that same file for people
    # who want a flake.
    #
    # `github:` and not the `git@` SSH remote it is cloned from. The repository
    # is public, so this needs no key -- which matters for hetztop, and for any
    # clone of this configuration that is not on a machine holding one.
    phabfive = {
      url = "github:Lillecarl/phabfive/nix-packaging";
      flake = false;
    };
    # A source tree, and not a flake: its flake pins its own nixpkgs, and its
    # modules build sops-install-secrets with `pkgs.callPackage ../..` from
    # ours. ../modules/secrets.nix imports them by path.
    sops-nix = {
      url = "github:Mic92/sops-nix";
      flake = false;
    };
    # A source tree on the fork's Fairphone 4 branch. ../default.nix calls its
    # own evaluator for `fp4`, which brings mobile-nixos's own nixpkgs pin.
    mobile-nixos = {
      url = "github:Lillecarl/mobile-nixos/fairphone-fp4";
      flake = false;
    };
    # A source tree: hosts/shitbox/secureboot.nix imports its module by path
    # and builds lzbt from our pkgs. Its default.nix brings its own crane and
    # rust-overlay pins.
    lanzaboote = {
      url = "github:nix-community/lanzaboote/v1.2.0";
      flake = false;
    };
    # Builds anyxonsh, vendored under ./pkgs/anyxonsh. Its build machinery
    # resolves Python dependencies flat through pyproject.nix rather than
    # through Nixpkgs' propagation -- see that tree's nix/bridge.nix for why.
    # Follows this repository's nixpkgs, so one package set builds it and no
    # second Nixpkgs is instantiated.
    pyproject-nix = {
      url = "github:pyproject-nix/pyproject.nix";
      inputs.nixpkgs.follows = "nixpkgs";
    };

    # The umbrella that owns easykubenix, which ./kube uses to turn Nix into
    # Kubernetes manifests for dynhetz's cluster.
    #
    # The umbrella and not easykubenix itself. easykubenix reads its siblings
    # -- pynix, adios -- from the umbrella's `nix/sources.lock`, and it
    # only skips fetching an umbrella of its own when it is handed that record.
    # Pinning the umbrella here and passing its `sources` on is what makes one
    # pin decide all of them; ../kube/default.nix does the passing.
    #
    # A plain `github:` tarball. The umbrella had submodules once and this
    # entry carried `submodules=1` for them; it holds none now, and every
    # project resolves from the lock instead. A tarball therefore carries the
    # whole of it.
    #
    # `flake = false` is what keeps a source tree unevaluated:
    # flake-compatish gives such a node its source only, and the entry
    # points here import what they want from it.
    nixidae = {
      url = "github:nixidae/nixidae";
      flake = false;
    };

    # pymux and the libraries it is built on. home/pymux.nix imports the
    # home-manager module out of this tree.
    #
    # `git+https` and `submodules=1`. Each library is a submodule, and a
    # GitHub tarball carries none of them.
    # The home-manager module builds its default package with `import ../.`
    # relative to itself, so an empty `pymux` directory fails that build.
    #
    # `flake = false` for the same reason as nixidae above. `default.nix` of
    # pyterm takes `pkgs`, so this configuration's package set builds it and
    # no second nixpkgs is instantiated. Its own flake wraps that same file
    # for people who want a flake.
    #
    # This needed an SSH key until pyterm's `.gitmodules` moved to https.
    # It named every submodule as `git@github.com:...`, and nix follows those
    # even from an https URL, so a keyless machine could not evaluate this
    # configuration at all. Re-checked at the pin below with a cold cache and
    # no key or agent: it fetches. Worth re-checking after an update, because
    # nothing in pyterm's own tests would catch a URL going back.
    pyterm = {
      url = "git+https://github.com/Lillecarl/pyterm?submodules=1";
      flake = false;
    };

    # A source tree, and not a flake, for the same reason as nixidae above:
    # `default.nix` takes `pkgs`, so this configuration's package set builds it
    # and no second nixpkgs is instantiated. No submodules, so a plain
    # `github:` fetch carries the whole tree.
    pyedit = {
      url = "github:Lillecarl/pyedit";
      flake = false;
    };

    # Bitwarden secrets for a command, released for a security key touch. A
    # source tree like pyedit: its default.nix takes `pkgs`.
    touchgate = {
      url = "github:Lillecarl/touchgate";
      flake = false;
    };

    # The phone shell's own VM test, which tests/domicile-android adds Android
    # to. A source tree: its default.nix brings its own vivarium and nixpkgs.
    domicile-svelte = {
      url = "github:Lillecarl/domicile-svelte";
      flake = false;
    };

    # The systemctl/journalctl reimplementation, from a source tree like
    # pyedit. Linux only in practice: it reads the journal and speaks D-Bus
    # directly, so ../home/linux/default.nix is the only place that installs
    # it.
    pystemctl = {
      url = "github:Lillecarl/pystemctl";
      flake = false;
    };

    # Agent configuration with the Nix module system. Only
    # ./home/loadout.nix reads it, so hosts that skip it never fetch it.
    # SSH, because the repository is private on Dynamist's GitLab: locking or
    # updating this input needs a key that GitLab accepts.
    loadout = {
      url = "git+ssh://git@gitlab.dynamist.cloud/dynamist/loadout";
      flake = false;
    };

    # The NixOS module with which a machine joins sg1's SPIRE. Only
    # ./hosts/dynhetz/spire-agent.nix reads it. Private, as loadout.
    solid-kubernetes = {
      url = "git+ssh://git@gitlab.dynamist.cloud/dynamist/solid-kubernetes";
      flake = false;
    };

    # mailfs, a pyfuse3 filesystem over IMAP. A source tree: its home-manager
    # module builds the package from its own src. Only dynhetz reads it
    # (./hosts/dynhetz/home.nix).
    mailfs = {
      url = "github:Lillecarl/mailfs";
      flake = false;
    };

    # TeamClaude, a local proxy that rotates Claude Code across several of
    # Carl's own subscriptions on quota. A source tree: its home-manager module
    # builds the package from its own src. Only dynhetz reads it.
    teamclaude = {
      url = "github:KarpelesLab/teamclaude";
      flake = false;
    };

    # The AI daemon: persistent ACP and native agents. A source tree like
    # pyedit; its default.nix also exports the home-manager module that
    # ./hosts/dynhetz/home.nix imports.
    aid = {
      url = "github:Lillecarl/aid";
      flake = false;
    };

    # Hey Carl, the personal app framework hetztop serves at hey.lillecarl.com.
    # A source tree: ./hosts/hetztop/heycarl.nix imports its NixOS module,
    # which builds from this configuration's pkgs.
    heycarl = {
      url = "github:Lillecarl/heycarl";
      flake = false;
    };

    # Python bindings for Jujutsu, with a CLI and a TUI built on them.
    #
    # A source tree, and not a flake, for the same reason as nixidae above,
    # and here the tree agrees: its own flake declares no outputs at all. That
    # flake exists to produce the lock its `nix/compat.nix` reads, which is how
    # `nix-build -A pyjjui` works there without a flake store-copy.
    #
    # So this input carries a second lock, and evaluating the tree fetches the
    # nodes that lock names -- flake-compatish and pyproject-nix. Cheap, and
    # unavoidable without vendoring the packaging.
    pyjj = {
      url = "github:Lillecarl/pyjj";
      flake = false;
    };

    # Slack automation CLI for AI agents. A source tree, not the flake: this
    # calls ./nix/package.nix directly, pinned to v0.10.2 in the overlay
    # rather than the version its own nix/sources.json names.
    agent-slack = {
      url = "github:stablyai/agent-slack";
      flake = false;
    };
  };
  outputs =
    inputs:
    let
      default = import ./default.nix;
    in
    {
      nixosConfigurations.hetztop = default.hetztopSystem { system = "x86_64-linux"; };
      nixosConfigurations.dynhetz = default.dynhetzSystem { system = "x86_64-linux"; };
      darwinConfigurations.macbook = default.macbookSystem { system = "aarch64-darwin"; };
    };
}
