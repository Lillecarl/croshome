# A QEMU runner with Venus (guest Vulkan over virtio-gpu) on an Apple
# silicon host: guest Mesa venus -> virtio-gpu -> virglrenderer -> MoltenVK
# -> Metal.
#
# Upstream QEMU and virglrenderer lack the macOS host side of Venus, so both
# come from UTM's forks, at the revisions UTM itself pins in
# https://github.com/utmapp/UTM/blob/main/patches/sources.
#
# The GPU test, which powers off when it finishes:
#   nix build --file hosts/macbook/venus-vm run && ./result/bin/venus-vm
# A Linux desktop on the whole screen (./desktop.nix), as `niri` or `domicile`:
#   nix build --file hosts/macbook/venus-vm niri && ./result/bin/macdesk
{
  pkgs ? import /etc/nixpkgs { system = "aarch64-darwin"; },
  domicileSrc ? fetchTree (builtins.fromJSON (builtins.readFile ../../../flake.lock))
    .nodes.domicile.locked,
  # This repository's own inputs, overlay and home modules, for `domicile`.
  croshome ? import ../../..,
}:
let
  inherit (pkgs) lib;
  hostPkgs = pkgs;

  # UTM's QEMU includes epoxy/egl.h whenever OpenGL is on; ANGLE supplies
  # the EGL headers here and libEGL at runtime. It ships only angle.pc, and
  # libepoxy asks pkg-config for `egl`.
  angleEgl = pkgs.writeTextDir "lib/pkgconfig/egl.pc" ''
    Name: egl
    Description: EGL from ANGLE
    Version: ${pkgs.angle.version}
    Libs: -L${pkgs.angle}/lib -lEGL
    Cflags: -I${pkgs.angle}/include
  '';

  # Upstream libepoxy hard-codes PLATFORM_HAS_EGL 0 on __APPLE__.
  libepoxy = pkgs.libepoxy.overrideAttrs (old: {
    src = pkgs.fetchFromGitHub {
      owner = "utmapp";
      repo = "libepoxy";
      rev = "bf98587477fe68d07b93319ece7b40a7d0e2eabe";
      hash = "sha256-S+tcnL0UojdU4U3qqMQOiOwO8/6Ic2ghI3YUcUUK7DM=";
    };
    # epoxy/egl.h includes EGL/eglplatform.h, but neither UTM's meson nor
    # epoxy.pc passes the egl include path on: UTM builds into one shared
    # prefix. Propagating ANGLE puts its include/ on every consumer's path.
    propagatedBuildInputs = old.propagatedBuildInputs or [ ] ++ [
      angleEgl
      pkgs.angle
    ];
    # UTM bundles ANGLE as frameworks inside its app; point at the dylibs.
    postPatch = old.postPatch or "" + ''
      substituteInPlace src/dispatch_common.c \
        --replace-fail '"EGL.framework/Versions/Current/EGL"' '"${pkgs.angle}/lib/libEGL.dylib"' \
        --replace-fail '"GLESv1_CM.framework/Versions/Current/GLESv1_CM"' '"${pkgs.angle}/lib/libGLESv1_CM.dylib"' \
        --replace-fail '"GLESv2.framework/Versions/Current/GLESv2"' '"${pkgs.angle}/lib/libGLESv2.dylib"'
    '';
    mesonFlags = map (flag: if flag == "-Degl=no" then "-Degl=yes" else flag) old.mesonFlags;
  });

  # UTM's MoltenVK adds robustness2 (zink needs nullDescriptor), geometry
  # shaders, and host pointer imports into non-host-visible memory types,
  # which its virglrenderer pin relies on. It needs UTM's SPIRV-Cross.
  spirv-cross = pkgs.spirv-cross.overrideAttrs {
    version = "1.4.357.0-utm";
    src = pkgs.fetchFromGitHub {
      owner = "utmapp";
      repo = "SPIRV-Cross";
      rev = "939b40b33a44443c404c4078823c406e3c94866f";
      hash = "sha256-YeiKovpy41nXCn0jbMbTi0Y/3VxUitFrDaHfyxGsQEU=";
    };
    # UTM's robustness2 path declares a pointer-typed size name for an
    # arrayed descriptor but uses it as a scalar, which Metal rejects.
    # Index element 0 for single-element arrays (zink wraps a lone
    # uniform block in struct[1]).
    # UTM's geometry-to-mesh wrapper passes arrayed discrete resources by
    # array name while the inner function declares per-element parameters,
    # drops gl_PrimitiveID, and scales the first-vertex index backwards.
    # Forward elements, carry the primitive ID through the payload, scale
    # non-strip draws up. All three generated shaders compile under
    # Apple's Metal toolchain (checked locally with xcrun metal).
    # The wrapper also ignored the draw's first vertex and fetched odd
    # strip triangles with flipped winding; with moltenvk-mesh-base-vertex
    # it adds the base vertex and uses Vulkan's strip order.
    # mesh-vertex-formats, here and in MoltenVK: the wrapper fetches each
    # attribute itself, and read packed bytes, shorts and halves as floats
    # and per-instance attributes per vertex. Chromium draws with both.
    patches = [
      ./spirv-cross-robust-size-index.patch
      ./spirv-cross-mesh-wrapper.patch
      ./spirv-cross-mesh-base-vertex.patch
      ./spirv-cross-mesh-vertex-formats.patch
      # With its MoltenVK half: the mesh path ignored a draw's first
      # instance. Every draw Firefox makes has one.
      ./spirv-cross-mesh-base-instance.patch
      # Mesa's blit shader names a variable `sampler`, a type in Metal, which
      # then rejects the shader. Firefox's whole page went through it.
      ./spirv-cross-reserve-sampler.patch
      # With its MoltenVK half: a triangle fan became an indirect draw, which
      # the mesh path drops. Mesa's blits are fans.
      ./spirv-cross-mesh-fans.patch
      # Mesa uploads a texture from a buffer with a draw that sets the layer.
      # The two mesh halves disagreed on its place, and the upload was lost.
      ./spirv-cross-mesh-mask-layer.patch
      # The bounds check on an array of uniform buffers took the array of their
      # sizes for one size, and Metal rejected the shader. Kitty has two.
      ./spirv-cross-robust-descriptor-index.patch
    ];
  };

  moltenvk =
    (pkgs.moltenvk.override {
      inherit spirv-cross;
      # UTM builds without it, and the fork's mesh pipeline path sets the
      # private properties on MTLMeshRenderPipelineDescriptor, which lacks them.
      enablePrivateAPIUsage = false;
    }).overrideAttrs
      (finalAttrs: old: {
        version = "1.4.2-utm";
        src = pkgs.fetchFromGitHub {
          owner = "utmapp";
          repo = "MoltenVK";
          rev = "05604465d691118cfd20f53a48ecf1aad9c12f93";
          hash = "sha256-fVIJ7kihxxmQ8eEiIEHsAFUe/JiEQ4p4xkxYw2WuJMU=";
        };
        # MoltenVK offers host image copy on depth formats, then gives a
        # depth attachment with that usage memoryTypeBits 0: attachments
        # need private memory, host copy forbids it. zink asks for the
        # usage whenever it is offered, so no window depth buffer could be
        # allocated and every zink frame failed its depth test. Upstream
        # main has the same code.
        # The geometry (mesh) draw path dropped firstVertex and
        # vertexOffset, and uploaded the draw info before marking strips.
        patches = old.patches or [ ] ++ [
          ./moltenvk-depth-no-host-transfer.patch
          ./moltenvk-mesh-base-vertex.patch
          ./moltenvk-mesh-vertex-formats.patch
          ./moltenvk-mesh-base-instance.patch
          ./moltenvk-mesh-lines.patch
          ./moltenvk-mesh-draw-info-slot.patch
          ./moltenvk-mesh-fans.patch
        ];
        # nixpkgs renames the SPIRV-Cross namespace; the fork spells it once.
        # pipelineCacheUUID hashes the source revision, which these patches
        # leave alone, so guest Mesa accepted program binaries that Chromium
        # stored under an older build, and drew rounded borders as blue
        # boxes. The output path changes with every patch and input.
        postPatch = old.postPatch + ''
          substituteInPlace MoltenVK/MoltenVK/GPUObjects/MVKPipeline.mm \
            --replace-fail "MVK_spirv_cross::" "spirv_cross::"
          substituteInPlace Scripts/gen_moltenvk_rev_hdr.sh \
            --replace-fail 'MVK_GIT_REV=${finalAttrs.src.rev}' 'MVK_GIT_REV=$(printf %s "$out" | sha256sum | cut -c1-40)'
        '';
      });

  virglrenderer =
    (pkgs.virglrenderer.override {
      inherit libepoxy;
      vulkanSupport = true;
      nativeContextSupport = false;
    }).overrideAttrs
      (old: {
        version = "1.3.0-utm";
        src = pkgs.fetchFromGitHub {
          owner = "utmapp";
          repo = "virglrenderer";
          rev = "5d26f605f50f8e22002ec6db5fb775e1992d4e96";
          hash = "sha256-LYIbB2AUA9LZPA8hE0ZXnScoQkaPJMss5ZqOWUXcPig=";
        };
        # A guest compositor imports a 10-bit BGR Venus buffer (zink picks
        # A2R10G10B10 for a 10-bit EGL config) as MTLPixelFormatBGR10A2Unorm,
        # which ANGLE cannot sample: the window shows opaque black. Wrap it
        # as RGB10A2Unorm with a red/blue sampling swizzle instead.
        # Without dma_buf on macOS, exported memory is shm. Venus refused to
        # import it into another Vulkan context, which is how Chromium shares
        # buffers between its processes, and the failed import wedged the ring.
        patches = [
          ./virglrenderer-metal-bgr10a2-import.patch
          ./virglrenderer-venus-import-shm.patch
        ];
        mesonFlags = old.mesonFlags ++ [
          (lib.mesonBool "tests" false)
          (lib.mesonBool "check-gl-errors" false)
          (lib.mesonOption "render-server-mode" "process")
        ];
      });

  qemu =
    (pkgs.qemu.override {
      inherit libepoxy virglrenderer;
      hostCpuTargets = [ "aarch64-softmmu" ];
      openGLSupport = true;
      virglSupport = true;
      rutabagaSupport = false;
      guestAgentSupport = false;
      # openGLSupport pulls these in unconditionally; both are Linux-only.
      libgbm = null;
      libdrm = null;
    }).overrideAttrs
      (old: {
        version = "10.0.12-utm";
        src = pkgs.fetchurl {
          url = "https://github.com/utmapp/qemu/releases/download/v10.0.12-utm/qemu-10.0.12-utm.tar.xz";
          hash = "sha256-fJYFKQs0FS3ruELpZaVdLk+7pHk+U2q2d7QCfl3Auho=";
        };
        patches = lib.filter (p: lib.elem (baseNameOf p) [ "skip-macos-icon.patch" ]) old.patches ++ [
          (pkgs.fetchurl {
            url = "https://raw.githubusercontent.com/utmapp/UTM/7eadb056ae0f91d979059544d0ddcd2d5a40be92/patches/qemu-10.0.12-utm.patch";
            hash = "sha256-BaRtXlL9Zi6NQL0o0jwM9wL5LMKKg+yonp7hTBZGruc=";
          })
          # Offer VIRTIO_GPU_F_BLOB_ALIGNMENT (Linux 7.2) at the host page
          # size, as libkrun does. Without it the guest places Venus's
          # ring blob 4K-aligned and QEMU aborts on its first access.
          ./qemu-blob-alignment.patch
          # zoom-to-fit did nothing under GL, full screen forced the window's
          # size, and there was no chord to leave it: Ctrl+Option+F does, also
          # while the guest has the keyboard. In full screen the pointer
          # cannot leave into the strip beside the camera notch.
          ./qemu-cocoa-fullscreen.patch
          # A trackpad's scroll reached the guest as one wheel notch for each
          # event, vertical only. This carries its distance, through
          # virtio-tablet and virtio-mouse.
          ./qemu-fine-scroll.patch
        ];
        # For virtiofs. QEMU supports vhost-user on macOS but leaves it out
        # unless asked. vhost-net includes a Linux header the tarball lacks.
        configureFlags = old.configureFlags ++ [
          "--enable-vhost-user"
          "--disable-vhost-net"
        ];
      });

  virtiofsd = pkgs.callPackage ./virtiofsd.nix { };

  nixosGuest =
    module:
    import "${pkgs.path}/nixos" {
      system = "aarch64-linux";
      configuration.imports = [
        gpuGuest
        module
      ];
    };

  # What every guest needs for GL and Vulkan on the host's GPU.
  gpuGuest =
    { modulesPath, pkgs, ... }:
    {
      imports = [ "${modulesPath}/virtualisation/qemu-vm.nix" ];

      config = {
        system.stateVersion = "26.11";

        # Linux 7.2 is the first with VIRTIO_GPU_F_BLOB_ALIGNMENT, which
        # ./qemu-blob-alignment.patch offers.
        boot.kernelPackages = pkgs.linuxPackages_latest;

        hardware.graphics.enable = true;
        hardware.graphics.package = pkgs.mesa.overrideAttrs (old: {
          patches = old.patches or [ ] ++ [
            # Venus presents from its own thread, which can sit in the legacy
            # FIFO wait while the application retires the swapchain on a
            # resize; vkcube under niri deadlocked in about 1 run in 3.
            ./mesa-wsi-wl-retired-fifo-wait.patch
            # kopper (zink on Wayland) invalidates depth/stencil through
            # glthread on every swap. The attachment can reach that path
            # without backing storage on Venus, which segfaulted es2gears
            # in discard_attachments. Guard each NULL and log which fired.
            ./mesa-zink-discard-null.patch
            # Always create graphics pipelines synchronously. An async
            # create on another ring can reach the host after a command
            # buffer that binds the new pipeline, and the host then fails
            # the bind lookup. Cross-ring seqno chaining is still TODO
            # in vn_get_target_ring.
            ./mesa-venus-sync-pipeline-create.patch
            # zink's provoking-vertex lowering loads PrimitiveId as a
            # system value even when the generated passthrough GS already
            # carries it as a varying, emitting two BuiltIn-PrimitiveId
            # inputs. Strict consumers reject the module. Reuse the
            # varying when it exists.
            ./mesa-zink-pv-primitive-id-dedup.patch
            # UTM's MoltenVK geometry-to-mesh path bakes the pipeline
            # vertex input state into the object shader at compile time;
            # dynamic vertex input state and dynamic strides never reach
            # it, so every fetch uses stride 0 and all triangles are
            # degenerate. Force fully static vertex input with real
            # strides baked into the pipeline.
            ./mesa-zink-venus-static-vertex-input.patch
          ];
        });

        # Every guest passes `-display cocoa,gl=es`: EGL through ANGLE.
        # virglrenderer imports a Venus blob into GL (a Vulkan client
        # presenting to the compositor) only on EGL; on CGL (gl=core) the
        # compositor's context dies with EINVAL on PIPE_RESOURCE_SET_TYPE.
        virtualisation = {
          host.pkgs = hostPkgs;
          qemu.package = qemu;
          memorySize = 8192;
          cores = 8;
          graphics = true;
          qemu.options = [ "-device virtio-gpu-gl-pci,venus=on,blob=on,hostmem=4G" ];
        };
      };
    };

  desktopGuest =
    session:
    nixosGuest {
      imports = [
        ./desktop.nix
        session
      ];
    };
  niriGuest = desktopGuest ./niri.nix;
  domicileGuest = desktopGuest (
    import ./domicile.nix {
      domicileModule = "${domicileSrc}/distro/nix/nixos.nix";
      inherit croshome;
    }
  );

  guest = nixosGuest (
    { pkgs, ... }:
    {
      networking.hostName = "venus";

      environment.systemPackages = [
        pkgs.vulkan-tools
        pkgs.mesa-demos
      ];

      virtualisation = {
        diskImage = null;
        sharedDirectories.out = {
          source = "$VENUS_OUT";
          target = "/out";
        };
        qemu.options = [ "-display cocoa,gl=es" ];
      };

      programs.niri.enable = true;

      # Root, so the test writes to the 9p share without an ownership map.
      # greetd refuses to start without default_session, even when
      # initial_session is the only session that ever runs.
      services.greetd =
        let
          session = {
            user = "root";
            # greetd drops session output; the test copies this file out.
            command = "${pkgs.bash}/bin/sh -c 'exec ${lib.getExe pkgs.niri} --config ${niriConfig pkgs} > /tmp/niri.log 2>&1'";
          };
        in
        {
          enable = true;
          settings.initial_session = session;
          settings.default_session = session;
        };

      # The console is the graphical tty, so a session that never comes up
      # leaves no trace on the host without this.
      systemd.services.venus-journal = {
        wantedBy = [ "multi-user.target" ];
        serviceConfig.Type = "oneshot";
        script = ''
          sleep 240
          journalctl -b --no-pager > /out/journal.txt 2>&1
          if [ ! -e /out/keep ]; then systemctl poweroff; fi
        '';
      };
    }
  );

  niriConfig =
    pkgs:
    pkgs.writeText "niri-venus.kdl" ''
      hotkey-overlay {
          skip-at-startup
      }
      spawn-at-startup "${lib.getExe (desktopTest pkgs)}"
    '';

  gltest =
    pkgs:
    pkgs.runCommandCC "venus-gltest" { buildInputs = [ pkgs.libGL ]; } ''
      mkdir -p $out/bin
      $CC -O2 -Wall ${./gltest.c} -o $out/bin/venus-gltest -lEGL -lGLESv2
    '';

  # Runs inside niri. Writes /out and powers off, unless /out/keep exists.
  desktopTest =
    pkgs:
    pkgs.writeShellApplication {
      name = "venus-desktop-test";
      runtimeInputs = [
        pkgs.bc
        pkgs.coreutils
        pkgs.elfutils
        pkgs.grim
        pkgs.procps
        # es2gears clears to black, so a window that never receives a
        # frame looks like one whose draws all fail. Clear to red.
        (pkgs.mesa-demos.overrideAttrs (old: {
          patches = old.patches or [ ] ++ [ ./mesa-demos-gears-red-clear.patch ];
        }))
        pkgs.systemd
        pkgs.util-linux
        pkgs.vulkan-tools
      ];
      text = ''
        exec > /out/desktop-test.txt 2>&1
        set +e
        dmesg | grep -E '\[drm\]'
        vulkaninfo --summary
        vulkaninfo > /out/vulkaninfo-full.txt 2>&1

        echo "== eglinfo, default GL driver"
        eglinfo -B -p wayland
        echo "== eglinfo, zink"
        MESA_LOADER_DRIVER_OVERRIDE=zink eglinfo -B -p wayland

        # Five runs: a deadlock on resize hit about 1 run in 3. A run still alive after 30s
        # is hung; record where vkcube and niri are blocked, then kill it.
        for run in 1 2 3 4 5; do
          echo "== vkcube run $run, 1000 frames"
          start=$(date +%s.%N)
          vkcube --wsi wayland --c 1000 &
          cube=$!
          sleep 3
          timeout 5 grim "/out/vkcube-$run.png"
          for _ in $(seq 27); do
            kill -0 "$cube" 2>/dev/null || break
            sleep 1
          done
          if kill -0 "$cube" 2>/dev/null; then
            echo "vkcube run $run HUNG"
            eu-stack -p "$cube" > "/out/vkcube-$run-stack.txt" 2>&1
            eu-stack -p "$(pidof niri)" > "/out/niri-$run-stack.txt" 2>&1
            timeout 5 grim "/out/vkcube-$run-hung.png"
            kill -9 "$cube"
          fi
          wait "$cube"
          echo "vkcube rc=$? seconds=$(echo "$(date +%s.%N) - $start" | bc)"
        done

        echo "== gltest, default GL driver"
        timeout 30 ${gltest pkgs}/bin/venus-gltest
        echo "== gltest, zink"
        MESA_LOADER_DRIVER_OVERRIDE=zink timeout 30 ${gltest pkgs}/bin/venus-gltest


        for driver in default zink; do
          echo "== es2gears_wayland, $driver"
          if [ "$driver" = zink ]; then
            export MESA_LOADER_DRIVER_OVERRIDE=zink
            # Log failing Venus calls: zink's first graphics pipeline is
            # unknown to the host renderer, which wedges the guest ring.
            export VN_DEBUG=result
            # Dump zink's SPIR-V: the host rejects the first graphics
            # pipeline (spirv-val errors plus a geometry stage gears never
            # asked for), so read what zink actually emits.
            export ZINK_DEBUG=spirv
          fi
          # Line-buffered, or timeout's SIGTERM drops the FPS lines.
          timeout 16 stdbuf -oL es2gears_wayland &
          gears=$!
          sleep 8
          grim "/out/es2gears-$driver.png"
          wait "$gears"
          # ZINK_DEBUG=spirv writes dumpNN.spv into the session cwd.
          cp dump*.spv /out/ 2>/dev/null
          unset MESA_LOADER_DRIVER_OVERRIDE VN_DEBUG ZINK_DEBUG
        done
        coredumpctl info --no-pager -1
        # The test powers off long before venus-journal's 240s sleep ends.
        journalctl -b --no-pager > /out/journal.txt 2>&1
        cp /tmp/niri.log /out/niri.log

        if [ ! -e /out/keep ]; then systemctl poweroff; fi
      '';
    };

  # qemu-common pins `virt-11.0` for darwin hosts; UTM's fork is QEMU 10.0.
  vmScript =
    guest:
    let
      script = "run-${guest.config.networking.hostName}-vm";
    in
    pkgs.runCommand script { meta.mainProgram = script; } ''
      mkdir -p $out/bin
      substitute ${guest.config.system.build.vm}/bin/${script} $out/bin/${script} \
        --replace-fail "-machine virt-11.0," "-machine virt-10.0,"
      chmod +x $out/bin/${script}
    '';

  vm = vmScript guest;

  # virglrenderer wraps Venus blobs as MTLTextures through ANGLE's Metal
  # device, which exists only on ANGLE's Metal backend; WebKit's ANGLE
  # (what UTM ships) defaults to it, nixpkgs' does not.
  hostGpuEnv = ''
    export VK_DRIVER_FILES=${moltenvk}/share/vulkan/icd.d/MoltenVK_icd.json
    export ANGLE_DEFAULT_PLATFORM=metal
  '';

  macdesk = pkgs.writers.writePython3Bin "macdesk" {
    flakeIgnore = [
      "E501"
      "W503"
    ];
  } (builtins.readFile ./macdesk.py);

  # `macdesk` fills the screen; `macdesk --window` does not.
  desktopFor =
    guest:
    pkgs.writeShellApplication {
      name = "macdesk";
      text = ''
        ${hostGpuEnv}
        exec ${lib.getExe macdesk} --vm=${lib.getExe (vmScript guest)} --virtiofsd=${lib.getExe virtiofsd} "$@"
      '';
    };

  run = pkgs.writeShellApplication {
    name = "venus-vm";
    text = ''
      export VENUS_OUT=''${VENUS_OUT:-$PWD/venus-out}
      mkdir -p "$VENUS_OUT"
      ${hostGpuEnv}
      # Host-side Vulkan validation: vkr enables VK_LAYER_KHRONOS_validation
      # with VKR_DEBUG=validate, so a failing host pipeline create logs its
      # reason instead of surfacing only as a guest bind lookup error.
      export VKR_DEBUG=validate
      export VK_LAYER_PATH=${pkgs.vulkan-validation-layers}/share/vulkan/explicit_layer.d
      # Full converted MSL per shader: Metal's error quotes one line, the
      # dump shows the declaration the failing use refers to.
      export MVK_CONFIG_SHADER_DUMP_DIR="$VENUS_OUT/mvkdump"
      export TMPDIR=''${TMPDIR:-/tmp}
      exec ${vm}/bin/run-venus-vm "$@"
    '';
  };
in
{
  inherit
    libepoxy
    moltenvk
    spirv-cross
    virglrenderer
    qemu
    virtiofsd
    niriGuest
    domicileGuest
    guest
    vm
    run
    ;
  niri = desktopFor niriGuest;
  domicile = desktopFor domicileGuest;
}
