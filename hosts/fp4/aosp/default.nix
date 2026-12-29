{
  lib,
  stdenvNoCC,
  fetchgit,
  buildFHSEnv,
}:
let
  # LineageOS's forks where their code ends up in a module (pin.py says why).
  # Not for system/core and hardware/interfaces: LineageOS's need its own
  # Soong and vendor/lineage. With these pins an unpatched
  # camera.device@3.4-external-impl equals the 2026-10-22 vendor image's in all
  # but the build-id.
  pins = lib.importJSON ./pins.json;

  sources = lib.mapAttrs (
    path: pin:
    fetchgit {
      name = "aosp13-" + lib.replaceStrings [ "/" "." ] [ "-" "_" ] path;
      inherit (pin) url rev hash;
    }
  ) pins.projects;

  # What Soong and Kati need before any module of their own.
  base = [
    "bionic"
    "build/bazel"
    "build/bazel_common_rules"
    "build/blueprint"
    "build/make"
    "build/pesto"
    "build/soong"
    "external/boringssl"
    "external/fmtlib"
    "external/go-cmp"
    "external/golang-protobuf"
    "external/googletest"
    "external/jemalloc_new"
    "external/jsoncpp"
    "external/libcap"
    "external/libcxx"
    "external/libcxxabi"
    "external/lz4"
    "external/pcre"
    "external/protobuf"
    "external/scudo"
    "external/selinux"
    "external/starlark-go"
    "external/tinyxml2"
    "external/zlib"
    "external/zstd"
    "frameworks/hardware/interfaces"
    "frameworks/native"
    "hardware/interfaces"
    "hardware/libhardware"
    "kernel/configs"
    "libnativehelper"
    "prebuilts/build-tools"
    "prebuilts/clang-tools"
    "prebuilts/clang/host/linux-x86"
    "prebuilts/gcc/linux-x86/host/x86_64-linux-glibc2.17-4.8"
    "prebuilts/go/linux-x86"
    "prebuilts/jdk/jdk11"
    "prebuilts/misc"
    "prebuilts/rust"
    "system/core"
    "system/hardware/interfaces"
    "system/libbase"
    "system/libfmq"
    "system/libhidl"
    "system/libhwbinder"
    "system/libprocinfo"
    "system/libvintf"
    "system/libziparchive"
    "system/logging"
    "system/memory/libdmabufheap"
    "system/sepolicy"
    "system/tools/aidl"
    "system/tools/hidl"
    "system/tools/xsdc"
    "system/unwinding"
  ];

  # AOSP brings its own clang, go and java, linked against /lib64/ld-linux-x86-64.so.2.
  mkEnv =
    tree:
    buildFHSEnv {
      name = "aosp13-env";
      targetPkgs =
        p: with p; [
          bc
          bison
          flex
          fontconfig
          freetype
          git
          gperf
          hostname
          libxcrypt-legacy
          libxml2
          lz4
          m4
          ncurses5
          openssl
          perl
          procps
          python3
          rsync
          unzip
          util-linux
          which
          zip
          zlib
        ];
      extraBwrapArgs = lib.mapAttrsToList (path: src: ''--ro-bind ${src} "$PWD/${path}"'') tree;
    };
in
{
  inherit sources;

  /**
    Build single vendor modules of Android 13 with AOSP's own Soong.

    Every project is bound read-only into the tree, so a patched project costs
    a build and copies no sources. Builds on x86_64-linux only: Soong 13
    refuses every other build host.

    # Inputs

    `modules`
    : Soong or Make module names

    `installed`
    : Files the modules install, as paths under /vendor. The build fails when one is missing

    `projects`
    : Paths of further projects from `pins.json`

    `replace`
    : Sources by project path: a patched AOSP project, or one AOSP does not have

    `arch`
    : "arm64" or "x86_64"

    Other attributes go to `mkDerivation`.

    # Type

    ```
    buildModules :: { modules :: [String], installed :: [String], ... } -> Derivation
    ```
  */
  buildModules =
    {
      modules,
      installed,
      projects ? [ ],
      replace ? { },
      arch ? "arm64",
      ...
    }@args:
    let
      tree =
        lib.getAttrs (base ++ projects) sources
        // {
          "device/waydroid/module" = ./product;
        }
        // replace;
      links = lib.concatMap (
        path:
        map (link: {
          target = "${path}/${link.src}";
          name = link.dest;
        }) (pins.projects.${path}.links or [ ])
      ) (lib.attrNames tree);
      env = mkEnv tree;
    in
    stdenvNoCC.mkDerivation (
      removeAttrs args [
        "modules"
        "installed"
        "projects"
        "replace"
        "arch"
      ]
      // {
        dontUnpack = true;
        dontFixup = true;
        preferLocalBuild = true;

        env = {
          ALLOW_MISSING_DEPENDENCIES = "true";
          BUILD_DATETIME = "1";
          BUILD_HOSTNAME = "nix";
          BUILD_NUMBER = "nix";
          BUILD_USERNAME = "nix";
          TERM = "dumb";
          USER = "nix";
        };

        buildPhase = ''
          runHook preBuild
          export HOME=$PWD/home
          mkdir home src
          cd src
          mkdir -p ${lib.escapeShellArgs (lib.attrNames tree)}
          ${lib.concatMapStrings (link: ''
            mkdir -p "$(dirname ${link.name})"
            ln -s --relative ${link.target} ${link.name}
          '') links}
          ${env}/bin/aosp13-env -c '
            . build/envsetup.sh && lunch nix_vendor_${arch}-userdebug \
              && m -j"$NIX_BUILD_CORES" ${lib.concatStringsSep " " modules}
          '
          runHook postBuild
        '';

        installPhase = ''
          runHook preInstall
          mkdir $out
          cd out/target/product/generic_${arch}/vendor
          cp --parents ${lib.escapeShellArgs installed} $out/
          runHook postInstall
        '';
      }
    );
}
