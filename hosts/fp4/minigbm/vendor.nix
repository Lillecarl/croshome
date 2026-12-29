/**
  Waydroid's gralloc for the FP4, built by AOSP 13's own Soong in the Nix sandbox.

  Each AOSP project is its own fixed-output fetch, bound read-only into the tree.
*/
{
  lib,
  stdenvNoCC,
  fetchgit,
  buildFHSEnv,
  minigbm,
  libdrm,
  libgbm,
  product,
}:
let
  pins = lib.importJSON ./pins.json;

  projects = import ./sources.nix { inherit lib fetchgit; } // {
    "external/libdrm" = libdrm;
    "external/minigbm" = minigbm;
    "prebuilts/waydroid-gbm" = libgbm;
    "device/waydroid/minigbm" = product;
  };

  links = lib.concatLists (
    lib.mapAttrsToList (
      path: pin:
      map (link: {
        target = "${path}/${lib.elemAt link 0}";
        name = lib.elemAt link 1;
      }) pin.links
    ) pins
  );

  # AOSP brings its own clang, go and java, linked against /lib64/ld-linux-x86-64.so.2.
  env = buildFHSEnv {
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
    extraBwrapArgs = lib.mapAttrsToList (path: src: ''--ro-bind ${src} "$PWD/${path}"'') projects;
  };

  modules = [
    "libminigbm_gralloc_gbm_mesa"
    "android.hardware.graphics.allocator@4.0-service.minigbm_gbm_mesa"
    "android.hardware.graphics.mapper@4.0-impl.minigbm_gbm_mesa"
    "gralloc.minigbm_gbm_mesa"
    "libgbm_mesa_wrapper"
  ];
in
stdenvNoCC.mkDerivation {
  pname = "waydroid-minigbm-vendor";
  version = "0-unstable-2026-12-17";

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
    mkdir -p ${lib.escapeShellArgs (lib.attrNames projects)}
    ${lib.concatMapStrings (link: ''
      mkdir -p "$(dirname ${link.name})"
      ln -s --relative ${link.target} ${link.name}
    '') links}
    ${env}/bin/aosp13-env -c '
      . build/envsetup.sh && lunch minigbm_arm64-userdebug \
        && m -j"$NIX_BUILD_CORES" ${lib.concatStringsSep " " modules}
    '
    runHook postBuild
  '';

  installPhase = ''
    runHook preInstall
    mkdir $out
    cd out/target/product/generic_arm64/vendor
    find . -type f \( -name '*minigbm*' -o -name libgbm_mesa_wrapper.so \) -exec cp --parents {} $out/ \;
    test -s $out/lib64/libminigbm_gralloc_gbm_mesa.so
    runHook postInstall
  '';
}
