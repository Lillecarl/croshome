### `inputs` ahead of `final: prev:`, which one package below needs and the
### rest do not. Two consequences, neither obvious from the line itself:
###
###   * This overlay is no longer applicable to a bare nixpkgs. It closes over
###     ../flake.lock through `inputs`, so it belongs to this repository rather
###     than being a file that can be lifted out of it.
###   * It is applied by `pkgsFor` in ../default.nix, so every attribute here
###     exists on all three hosts -- cros included, which is otherwise kept
###     deliberately thin. Nix is lazy, so an attribute nothing references
###     costs nothing.
inputs: final: prev:
let
  # Jool at 4.1.15 plus an unmerged upstream PR, because no released Jool
  # builds against this kernel.
  #
  # ../hosts/dynhetz/nat64.nix wants Jool for NAT64. nixpkgs ships 4.1.14, and
  # neither that nor 4.1.15 links against 7.2:
  #
  #   ERROR: modpost: "snmp_fold_field" [jool_common.ko] undefined!
  #
  # The kernel stopped exporting that symbol. NICMx/Jool#456, "stats: fix v7.2
  # loss of snmp_fold_field()", is the fix. It is still open, and it was opened
  # on 2026-08-11 -- months after 4.1.15 shipped -- so waiting for a release is
  # not an option that exists yet. It touches one file, src/mod/common/stats.c,
  # in two hunks.
  #
  # All three facts were checked by building, not by reading release notes:
  # 4.1.14 fails, 4.1.15 fails the same way, 4.1.15 with the PR succeeds.
  #
  # The patch is pinned by hash, so a force-push to that PR fails the fetch
  # loudly instead of quietly building something else.
  #
  # Drop this whole block when Jool releases a version carrying the fix.
  joolVersion = "4.1.15";

  joolSrc = final.fetchFromGitHub {
    owner = "NICMx";
    repo = "Jool";
    tag = "v${joolVersion}";
    hash = "sha256-I+cgxOONq8LZWlpVaqXW+MmEKts/dQAr7Hs8uC6N8/w=";
  };

  joolPr456 = final.fetchpatch {
    url = "https://github.com/NICMx/Jool/pull/456.patch";
    # 2026-09-14: the URL had a typo (NICXmx) that hid until nix-gc collected
    # the old fetch result, and the fetch that followed brought a new hash --
    # the PR was pushed to again since the pin. Re-read the patch on re-pin:
    # it must stay one file, src/mod/common/stats.c, and keep the subject.
    hash = "sha256-EcfBwFKOSFQOBWl8s5Pa2/RJg9lH1ziGzvV4ap2505M=";
  };

  # The pyterm collection's packages, built by this repository's package
  # set. The TUI check's multiplexer comes from here.
  pyterm = import inputs.pyterm { pkgs = final; };

  # The pyjj tree, the same way: its `default.nix` takes `pkgs`, so this
  # package set builds it and no second nixpkgs is instantiated.
  #
  # `system` is passed rather than left to its default, which is
  # `builtins.currentSystem` -- a builtin a pure flake evaluation cannot read,
  # and ../flake.nix does state nixosConfigurations. Nothing forces it today,
  # so this keeps a trap out rather than fixing a break.
  #
  # Take named attributes from this, never the whole set.
  #
  # `rev` is what `pyjj version` names. A locked input carries one; an
  # overrides.nix checkout does not, and pyjj then reads its own git HEAD.
  pyjj = import inputs.pyjj (
    {
      pkgs = final;
      inherit (final.stdenv.hostPlatform) system;
    }
    // final.lib.optionalAttrs (inputs.pyjj ? rev) { inherit (inputs.pyjj) rev; }
  );

  # pydd builds a third-party project from its own lock file: one node per
  # package, planned in the build. Recursive mode on released Nix, because
  # the daemon here has `recursive-nix` and no `builder-rpc-v0`. huggorm is
  # only evaluated, never built: the `cli` writer shells out to `nix`.
  pydd =
    let
      sources = import (inputs.nixidae.outPath + "/pydd/nix/sources.nix");
      # huggorm's own default: the planners and the bindings share its Python.
      huggormPkgs = import sources.nixpkgs { };
      huggormSet = import sources.huggorm {
        inherit sources;
        pkgs = huggormPkgs;
      };
    in
    final.callPackage (inputs.nixidae.outPath + "/pydd/lib") {
      huggorm = huggormSet.lanes.nix_2_35.huggorm;
      inherit ((import sources.nixvenv { pkgs = huggormPkgs; }).lib) nixvenv;
      nix = final.nixVersions.nix_2_35;
      writer = "cli";
      plannerProtocol = "recursive";
    };
in
{
  # The kernel module. `patches = [ ]` drops the Alpine kernel-6.18 patch
  # nixpkgs carries for 4.1.14: 4.1.15 already has those changes and the patch
  # no longer applies, which is how a plain version bump fails first.
  linuxPackages_latest = prev.linuxPackages_latest.extend (
    _: kprev: {
      jool = kprev.jool.overrideAttrs (_: {
        version = joolVersion;
        src = joolSrc;
        patches = [ joolPr456 ];
      });
    }
  );

  # The CLI, moved in lockstep. Jool's netlink protocol is versioned and the
  # tool refuses a module it does not match, so bumping one alone trades a
  # build failure for a runtime one.
  #
  # No `patches` override here: nixpkgs' own validate-config.patch adds the
  # `jool file check` subcommand that the NixOS module's build-time validation
  # runs, and it still applies to 4.1.15 -- checked by building it.
  jool-cli = prev.jool-cli.overrideAttrs (_: {
    version = joolVersion;
    src = joolSrc;
  });

  # `secrets`, the front end to ../secrets/sops. In the overlay so `nix run
  # --file . pkgs.croshome-secrets` works on a machine this configuration has
  # never activated.
  # keyutils passed by hand: the Python set has its own `keyutils` binding,
  # which has no keyctl.
  croshome-secrets = final.python3Packages.callPackage ./secrets { inherit (final) keyutils; };

  claude-code =
    let
      baseUrl = "https://downloads.claude.ai/claude-code-releases";
      version = final.lib.strings.trim (
        builtins.readFile (
          builtins.fetchurl {
            url = "${baseUrl}/latest";
            name = "claude-code-latest-version";
          }
        )
      );
      # Upstream moved the binaries behind a release manifest: the platform
      # entry names the file (claude.zst today), which the package's
      # installPhase unzstds. Read the name instead of guessing it.
      manifest = final.lib.importJSON (
        builtins.fetchurl {
          url = "${baseUrl}/${version}/manifest.zst.json";
          name = "claude-code-manifest.json";
        }
      );
      platformKey = "${final.stdenv.hostPlatform.node.platform}-${final.stdenv.hostPlatform.node.arch}";
    in
    prev.claude-code.overrideAttrs (_: {
      inherit version;
      src = builtins.fetchurl {
        url = "${baseUrl}/${version}/${platformKey}/${manifest.platforms.${platformKey}.binary}";
      };
    });

  toad = final.python314.pkgs.callPackage ./toad.nix { };

  wrapty = final.python314.pkgs.callPackage ./wrapty { };

  vzlink = final.python314.pkgs.callPackage ./vzlink { };

  pyfan = final.python314.pkgs.callPackage ./pyfan { };

  deskmetrics = final.python314.pkgs.callPackage ./deskmetrics { };

  playlist-archiver = final.python314.pkgs.callPackage ./playlist-archiver { };

  qemuvm = final.python314.pkgs.callPackage ./qemuvm { };

  vmagent = final.python314.pkgs.callPackage ./vmagent { };

  # GPU transcription and diarization. Each is a new attribute with its own
  # override, never a change to whisper-cpp, torch or python3 themselves: those
  # would rebuild everything that depends on them, on every host.
  whisper-cpp-vulkan = prev.whisper-cpp.override { vulkanSupport = true; };
  whisper-cpp-cuda = prev.whisper-cpp.override { cudaSupport = true; };
  diarize-openvino = final.callPackage ./diarize { backend = "openvino"; };
  diarize-cuda = final.callPackage ./diarize { backend = "cuda"; };

  looking-glass-guest = final.callPackage ./looking-glass-guest { };

  remapper = final.callPackage ./remapper { python3 = final.python314; };

  # The xonsh bundle from Lillecarl/anyxonsh, vendored wholesale into
  # ./anyxonsh -- source tree and build machinery together, because the plan
  # is to iterate here rather than track upstream. Its nix/ directory bridges
  # Nixpkgs' Python package set into pyproject.nix's flat dependency resolver
  # (see that tree's nix/bridge.nix for why that exists); pyproject-nix comes
  # from the flake inputs, following this repository's nixpkgs.
  #
  # In the overlay rather than a host file so `nix run --file . pkgs.anyxonsh`
  # reaches it on a machine this configuration has never activated.
  #
  # The arguments below are the upstream default shell, verbatim. mkAnyxonsh
  # is additive by design, so a later change here cannot silently lose one of
  # these.
  anyxonsh =
    let
      pyproject-nix = import inputs.pyproject-nix { inherit (final) lib; };
      bridge = final.callPackage ./anyxonsh/nix/bridge.nix { inherit pyproject-nix; };
      mkAnyxonsh = final.callPackage ./anyxonsh/nix/mk-anyxonsh.nix {
        pkgs = final;
        inherit pyproject-nix bridge;
      };
    in
    mkAnyxonsh.mkAnyxonsh {
      pythonPackages = ps: [
        ps.libtmux
        ps.requests
        ps.rich
      ];
      xontribs = xs: [
        xs.xontrib-vox
        xs.xontrib-abbrevs
        # Nixpkgs' own xontrib-jedi fails one of its tests against the jedi
        # version currently in nixpkgs -- `nix build` on the bare
        # `xonsh.passthru.xontribs.xontrib-jedi` attribute fails identically, so
        # this is upstream's bug, not the bridge's. Skip that single test rather
        # than dropping a useful completion xontrib.
        (xs.xontrib-jedi.overridePythonAttrs (old: {
          disabledTests = (old.disabledTests or [ ]) ++ [ "test_special_tokens" ];
        }))
      ];
      # Packages Nixpkgs doesn't ship, built with pyproject.nix directly. Named in
      # `extraPackages` so they become real dependency edges in the venv spec.
      overlays = [
        (final.callPackage ./anyxonsh/nix/extra-packages.nix {
          ptkhxSrc = inputs.pyterm.outPath + "/ptkhx";
        })
      ];
      extraPackages = [
        # The `helix` xontrib's editor, from pyterm.
        "ptkhx"
        # From PyPI wheels
        "xontrib-term-integrations"
        "xontrib-cmd-durations"
        "xontrib-fish-completer"
        # Built from source: sdist tarball, and a git checkout
        "xontrib-output-search"
        "xontrib-fzf-widgets"
        "xontrib-envrc"
        # Built from source because it is patched -- see nix/extra-packages.nix.
        "xontrib-zoxide"
      ];

      paths = [
        # A stripped remote host inherits whatever PATH is already there, which
        # may not include a usable `ls`/`cat`/`env`. A shell that calls itself
        # complete brings its own.
        final.coreutils
        final.bat
        final.eza
        final.fd
        # xontrib-fzf-widgets shells out to `fzf`; nothing puts it on PATH for us
        # because nixpkgsPrebuilt discards wrapper scripts.
        final.fzf
        final.gitMinimal
        final.ripgrep
        # xontrib-zoxide shells out to `zoxide` -- it is a Rust binary, not a
        # Python dependency, so nothing in the venv would bring it along.
        final.zoxide
      ];
    };

  # The tmux-driven completion tests for the vendored anyxonsh, run by the
  # venv under test itself: libtmux is one of its Python dependencies, so no
  # second environment exists for tests alone. The script lives beside the
  # shell it exercises -- `pkgs/anyxonsh/tests/completions.py` -- and the
  # wrapper puts that same anyxonsh build on PATH for it to launch.
  #
  #   nix build --file . pkgs.anyxonsh-tests && ./result/bin/anyxonsh-tests
  #
  # tmux speaks neither the Kitty keyboard protocol nor its ANSI extensions,
  # so flows that depend on those need a pty and are out of scope here.
  anyxonsh-tests =
    final.runCommand "anyxonsh-tests"
      {
        nativeBuildInputs = [ final.makeWrapper ];
        meta.description = "tmux-driven completion tests for the vendored anyxonsh";
      }
      ''
        mkdir -p $out/bin
        makeWrapper ${final.anyxonsh.venv}/bin/python $out/bin/anyxonsh-tests \
          --add-flags "${./anyxonsh/tests/completions.py}" \
          --prefix PATH : ${final.anyxonsh}/bin
      '';

  kagi-mcp = final.python3.pkgs.callPackage ./kagi-mcp { };

  merged-file = final.python3.pkgs.callPackage ./merged-file { };

  pythonVenv = final.callPackage ./python-venv { };

  # ocahub entries removed: cross-agent messaging is off. The source
  # stays in ./ocahub, unevaluated.

  jj-hunk = final.callPackage ./jj-hunk.nix { inherit pydd; };

  # A pydd exercise across two lanes: the bun frontend from bun.lock, and the
  # Tauri desktop app and the headless server from Cargo.lock, which embed
  # it. An attribute set: `desktop`, `server`, and the frontends `native`
  # and `web`. No host installs it.
  kubecove = final.callPackage ./kubecove.nix { inherit pydd; };

  # vfkit with the memory balloon reachable over its REST API. Darwin only: it
  # wraps Apple's Virtualization.framework and does not exist elsewhere, so
  # naming prev.vfkit unconditionally would break evaluation on the Linux hosts.
  vfkit =
    if prev.stdenv.hostPlatform.isDarwin then
      # `inherit (prev) vfkit` is required, not tidiness. callPackage resolves
      # its arguments against the *final* package set even when reached through
      # `prev`, so leaving it implicit feeds this override back into itself and
      # evaluation dies with infinite recursion.
      prev.callPackage ./vfkit-balloon.nix { inherit (prev) vfkit; }
    else
      prev.vfkit;

  # Our fork, as pyterm builds it: the browser pyterm's checks judge. From
  # `prev`, since pyterm's build overrides this set's own qutebrowser.
  qutebrowser = (import inputs.pyterm { pkgs = prev; }).qutebrowser;

  foot = prev.foot.overrideAttrs (pattrs: {
    patches = pattrs.patches or [ ] ++ [
      ./0001-ignore-numlock.patch
    ];
  });

  # Shows /nix/store/<hash>-name as /n/s/<h>-name in the Command and CWD
  # columns. Display options: "Shorten Nix store paths"; htoprc key
  # shorten_nix_store_paths, on by default.
  htop = prev.htop.overrideAttrs (pattrs: {
    patches = pattrs.patches or [ ] ++ [
      ./htop-shorten-nix-store-paths.patch
    ];
  });

  # spotify-player with PulseAudio output instead of rodio/ALSA, so it plays
  # into pymux's forwarded speaker: pymux's private PipeWire sets
  # PULSE_SERVER in every pane, and a Pulse client follows it while an ALSA
  # one plays into the void (dynhetz has no ALSA->PipeWire route). Same
  # streaming/daemon/media-control features, only the sink moves.
  spotify-player = prev.spotify-player.override { withAudioBackend = "pulseaudio"; };

  # In the Python package set, so a plugin package can depend on it.
  plugd = final.python314.pkgs.plugd;

  pythonPackagesExtensions = prev.pythonPackagesExtensions ++ [
    (pfinal: pprev: {
      # The set's own jq is the Python binding, not the program.
      plugd = pfinal.callPackage ./plugd { inherit (final) jq; };

      # crccheck 1.3.1 is pure Python, but nixpkgs says platforms = linux, so
      # agent-python does not evaluate on darwin. There it builds, its tests
      # pass and CRC-32 of "123456789" is 0xcbf43926. Drop when nixpkgs widens
      # it (Lillecarl/nixpkgs#2317).
      crccheck = pprev.crccheck.overridePythonAttrs (old: {
        meta = old.meta // {
          platforms = final.lib.platforms.all;
        };
      });
      # libtmux 0.70.0 fails four tests on darwin, so tmuxp does not build. The
      # build directory, /nix/var/nix/builds/nix-<id>/pytest-of-<user>, makes three
      # tests' sockets 125-128 bytes; macOS caps the path at 103. The fourth
      # expects /tmp, and gets /private/tmp. Drop when nixpkgs disables them.
      libtmux = pprev.libtmux.overridePythonAttrs (old: {
        disabledTests =
          (old.disabledTests or [ ])
          ++ final.lib.optionals final.stdenv.hostPlatform.isDarwin [
            "test_long_symlinked_tmpdir_is_measured_after_resolving"
            "test_unusable_tmux_tmpdir_falls_back_to_tmp"
            "test_server_context_manager_spares_the_default_socket"
            "test_server_sessions_missing_socket_returns_empty"
          ];
      });
    })
  ];

  tmux-unscroll = prev.tmux.overrideAttrs {
    src = /home/lillecarl/Code/tmux;
  };

  hetztop-forward =
    let
      sessionConfig = prev.writeText "tmuxp.yaml" (
        builtins.toJSON {
          session_name = "hetztop-forwards";
          windows = [
            {
              window_name = "scripts";
              layout = "even-vertical";
              panes = [
                {
                  shell_command = final.lib.getExe (
                    final.writeShellApplication {
                      name = "hetztop-waypipe";
                      runtimeInputs = [
                        final.coreutils
                        final.openssh
                        final.waypipe
                      ];
                      text = # bash
                        ''
                          set -x

                          delay=1
                          max_delay=600  # 10 minutes

                          while true; do
                              if waypipe --unlink-socket --compress zstd --display wayland-1 --no-gpu ssh lillecarl@65.108.150.98; then
                                  delay=1
                                  sleep "$delay"
                              else
                                  echo "Failed, waiting ''${delay}s"
                                  sleep "$delay"
                                  delay=$((delay * 2))
                                  if [ "$delay" -gt "$max_delay" ]; then
                                      delay=$max_delay
                                  fi
                              fi
                          done
                        '';
                    }
                  );
                }
                {
                  shell_command = final.lib.getExe (
                    final.writeShellApplication {
                      name = "hetztop-ports";
                      runtimeInputs = [
                        final.coreutils
                        final.openssh
                        final.waypipe
                      ];
                      text = # bash
                        ''
                          set -x

                          delay=1
                          max_delay=600  # 10 minutes

                          while true; do
                              if ssh -L 8000:localhost:8000 lillecarl@65.108.150.98; then
                                  delay=1
                                  sleep "$delay"
                              else
                                  echo "Failed, waiting ''${delay}s"
                                  sleep "$delay"
                                  delay=$((delay * 2))
                                  if [ "$delay" -gt "$max_delay" ]; then
                                      delay=$max_delay
                                  fi
                              fi
                          done
                        '';
                    }
                  );
                }
              ];
            }
          ];
        }
      );
    in
    final.writeShellApplication {
      name = "hetztop-forwards";
      runtimeInputs = [
        final.tmuxp
      ];
      text = # bash
        ''
          set -euo pipefail
          tmuxp load ${sessionConfig}
        '';
    };

  # Scripted multi-file edits with dry-run diffs. Here rather than imported at
  # each use because two places want it: ../home/packages.nix installs the
  # binary, and ../home/agents.nix links the SKILL.md it ships at
  # share/skills/pyedit/pyedit. pyjj in its closure enables `pyedit -r`, and
  # aid-models (aid's model clients) enables `pyedit index build` and `search`.
  pyedit =
    (import inputs.pyedit.outPath {
      pkgs = final;
      inherit (pyjj) pyjj;
      aid-models = final.python3Packages.callPackage (inputs.aid.outPath + "/models/package.nix") { };
    }).pyedit;

  # Bitwarden secrets for a command, once a security key touch approves the
  # run. Here because two places want it: ../home/packages.nix installs the
  # CLI on every machine (the Mac enrolls and unlocks with the YubiKey), and
  # ../hosts/dynhetz/touchgate.nix runs the broker and links the pymux plugin.
  touchgate = (import inputs.touchgate.outPath { pkgs = final; }).touchgate;

  # Phabricator and Phorge from the shell. Here rather than imported at each
  # use because two places want it: ../home/packages.nix installs the binary,
  # and ../home/agents.nix links the SKILL.md it ships at
  # share/skills/phabfive/phabfive.
  phabfive = (import inputs.phabfive.outPath { pkgs = final; }).phabfive;

  # pynix, the Nix CLI, from the nixidae umbrella, so `nix flake update
  # nixidae` moves it together with the easykubenix that ../kube builds. Two
  # places want it, like pyedit: ../home/packages.nix installs the binary, and
  # ../home/agents.nix links the SKILL.md it ships at share/skills/pynix/pynix.
  # Everything here that evaluates Nix takes the Determinate lane: its
  # evaluator is the fastest.
  #
  # No `pkgs = final`: Determinate Nix pins its own wasmtime, which does not
  # build against this nixpkgs (nixidae/nixidae#2274). On nixidae's package
  # set it is also the build that nixidae's CI tests.
  pynix = (import inputs.nixidae { inherit (final.stdenv.hostPlatform) system; }).lanes.determinate.pynix;

  # vivarium's `vivarium`, `vivarium-eval` and `vivarium-mcp`, and the skill
  # it ships at share/skills/vivarium/vivarium. ../home/vivarium.nix installs
  # it, links the skill and registers the MCP server.
  vivarium =
    (import inputs.nixidae { inherit (final.stdenv.hostPlatform) system; }).lanes.determinate.vivarium;

  # Slack automation CLI for AI agents, from its own nix/package.nix rather
  # than its flake -- and at v0.10.1 rather than the version its
  # nix/sources.json names (0.5.2 at the tag). v0.10.2's release binaries
  # run as stock bun instead of the app (upstream issue
  # stablyai/agent-slack#169), so this stays one release behind until that
  # is re-cut. v0.10.1's asset dispatches correctly -- measured.
  #
  # Linux launches through the glibc loader, not autoPatchelf: the release
  # binaries are dynamically linked and run nowhere on NixOS as shipped,
  # but patching the ELF breaks bun's embedded-bundle lookup and the
  # binary falls back to acting as the bun CLI (measured both ways: raw
  # bytes dispatch, patched bytes do not). The wrapper keeps the bytes
  # intact. Mach-O needs nothing, so darwin stays exactly upstream's shape.
  agent-slack =
    let
      version = "0.10.1";
      assetBySystem = {
        aarch64-darwin = "agent-slack-darwin-arm64";
        x86_64-darwin = "agent-slack-darwin-x64";
        aarch64-linux = "agent-slack-linux-arm64";
        x86_64-linux = "agent-slack-linux-x64";
      };
      hashes = {
        aarch64-darwin = "sha256-fYyVT6UD/ADVPGnvwW7mEcIGunXxptSVzRF185usDag=";
        x86_64-darwin = "sha256-WM9mXagpNaDtg9mmfdiQb913FcLdfiV1Q7ocBvm8OJQ=";
        aarch64-linux = "sha256-YdU9FAGIliK1tmJJpGIxIuYHQnT1L3FWAstSmuKdln0=";
        x86_64-linux = "sha256-1xYOpi0/uy1PfPGs7U5Egy8BFNsGTp+Ap2JeH7fFHXk=";
      };
      loaderBySystem = {
        aarch64-linux = "ld-linux-aarch64.so.1";
        x86_64-linux = "ld-linux-x86-64.so.2";
      };
      system = final.stdenv.hostPlatform.system;
      onLinux = final.stdenv.hostPlatform.isLinux;
    in
    (final.callPackage (inputs.agent-slack.outPath + "/nix/package.nix") { }).overrideAttrs (old: {
      inherit version;
      src = final.fetchurl {
        url = "https://github.com/stablyai/agent-slack/releases/download/v${version}/${assetBySystem.${system}}";
        hash = hashes.${system};
      };
      nativeBuildInputs =
        (old.nativeBuildInputs or [ ]) ++ final.lib.optionals onLinux [ final.makeWrapper ];
      postInstall =
        (old.postInstall or "")
        + final.lib.optionalString onLinux ''
          mkdir -p $out/libexec
          mv $out/bin/agent-slack $out/libexec/agent-slack
          makeWrapper ${final.glibc}/lib/${loaderBySystem.${system}} $out/bin/agent-slack \
            --add-flags $out/libexec/agent-slack
        '';
    });

  # The privileged command queue: an agent enqueues with `aisudo CMD...`,
  # a human drains with `aisudo run` (plain in an entitled terminal, sudo
  # for root). Elevation needs a password and entitlements no agent session
  # has, so that half stays human-side by construction.
  aisudo = final.callPackage ./aisudo.nix { };

  # Built on this configuration's pyterm, so its libpymux and the pymux in
  # `pyterm` above come from one revision: their wire protocol still moves.
  aid =
    (import inputs.aid.outPath {
      pkgs = final;
      inherit (inputs) pyterm;
    }).aid;

  # `pyjj`, the CLI, and `pyjjui`, the TUI. Both rest on pyjj-bindings, which
  # compiles jj-lib and the crate tree under it from source -- so the first
  # build of either is a long Rust build, and the second is free.
  inherit (pyjj) pyjj-cli pyjjui;

  # The jj release that pyjj-bindings' jj-lib pins and pyjj's parity tests
  # run against, so the CLI and the library read one repository format.
  jujutsu = pyjj.jj;

  # The T3 Code server, built from latest main at every rebuild -- see the
  # file. Server workspace only: the CLI bundle plus the web client it
  # serves, no desktop/electron/mobile. The dynhetz user service in
  # ../hosts/dynhetz/home.nix runs it headless.
  t3code = final.callPackage ./t3code.nix { inherit pydd; };
}
