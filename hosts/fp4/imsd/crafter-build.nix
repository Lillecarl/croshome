{
  lib,
  stdenv,
  fetchgit,
  llvmPackages,
  symlinkJoin,
  runCommand,
  makeWrapper,
  cmake,
  python3,
  glslang,
}:

let
  # libc++ clang linking through the LLVM bintools: crafter-build passes
  # -fuse-ld=lld on every link, and only the wrapped ld.lld sets the
  # dynamic linker and rpath the way the store needs.
  clang = llvmPackages.libcxxClang.override { bintools = llvmPackages.bintools; };
  # Only the one tool: clang-tools' lib is a symlink, which symlinkJoin would
  # take whole and so hide libc++.
  clangScanDeps =
    let
      tools = llvmPackages.clang-tools.override { enableLibcxx = true; };
    in
    runCommand "clang-scan-deps-${tools.version}" { } ''
      mkdir -p $out/bin
      ln -s ${tools}/bin/clang-scan-deps $out/bin/
    '';

  # One prefix shaped like the Flatpak's /app, for CRAFTER_BUILD_LLVM_DIR:
  # bin/clang++ and friends, share/libc++/v1/std.cppm, include/c++/v1 (the
  # libc++ release check), lib/libclang.so and include/clang-c (the linter).
  # The wrapped clang comes first, so its clang++ wins over the unwrapped one.
  toolchain = symlinkJoin {
    name = "crafter-build-toolchain-${clang.version}";
    paths = [
      clang
      llvmPackages.bintools
      # crafter-build scans module imports with clang-scan-deps, which reads
      # the compile command in-process and so never sees the flags the cc
      # wrapper adds. The clang-tools wrapper puts them on CPATH.
      clangScanDeps
      llvmPackages.llvm
      llvmPackages.clang-unwrapped
      llvmPackages.clang-unwrapped.lib
      llvmPackages.clang-unwrapped.dev
      llvmPackages.libcxx
      llvmPackages.libcxx.dev
    ];
  };
in
stdenv.mkDerivation (finalAttrs: {
  pname = "crafter-build";
  version = "6.5.0";
  __structuredAttrs = true;
  strictDeps = true;

  # The forge serves no archives (404), so fetchFromForgejo cannot be used.
  src = fetchgit {
    url = "https://forgejo.catcrafts.net/Catcrafts/Crafter.Build.git";
    rev = "c14452848197399448ec6a0f1c93bcc27d6a48be";
    hash = "sha256-uYOmVHjn2CV3vw3z35rV/PezGMr/OeArBUVfKyT3+zE=";
  };

  nativeBuildInputs = [
    cmake
    python3
    makeWrapper
  ];

  # _FORTIFY_SOURCE turns printf and friends into internal-linkage inlines,
  # which libc++'s std.cppm cannot export.
  hardeningDisable = [
    "fortify"
    "fortify3"
  ];

  # build.sh drives cmake itself.
  dontUseCmakeConfigure = true;

  env = {
    CRAFTER_BUILD_LLVM_DIR = "${toolchain}";
    CRAFTER_BUILD_VERSION = finalAttrs.version;
    CRAFTER_BUILD_MARCH = if stdenv.hostPlatform.isAarch64 then "armv8-a" else "x86-64-v2";
    CRAFTER_BUILD_MTUNE = "generic";
    # build.sh asks llvm-config for clang-c/Index.h, which lives in
    # clang's dev output, not LLVM's.
    NIX_CFLAGS_COMPILE = "-isystem ${lib.getDev llvmPackages.clang-unwrapped}/include";
  };

  # build.sh clones glslang's default branch into build/glslang when it has
  # no .git there; hand it the nixpkgs release instead.
  postPatch = ''
    mkdir -p build/glslang
    cp -r --no-preserve=mode ${glslang.src}/. build/glslang/
    mkdir build/glslang/.git
  '';

  buildPhase = ''
    runHook preBuild
    export CMAKE_BUILD_PARALLEL_LEVEL=$NIX_BUILD_CORES
    ./build.sh
    runHook postBuild
  '';

  installPhase = ''
    runHook preInstall
    install -Dm755 bin/crafter-build $out/bin/crafter-build
    install -Dm644 lib/libcrafter-build.a $out/lib/libcrafter-build.a
    mkdir -p $out/share
    cp -r share/crafter-build $out/share/
    wrapProgram $out/bin/crafter-build \
      --set-default CRAFTER_BUILD_LLVM_DIR ${toolchain} \
      --prefix PATH : ${toolchain}/bin
    runHook postInstall
  '';

  passthru = {
    inherit toolchain;
    inherit (llvmPackages) libcxx;
  };

  meta = {
    description = "C++26 modules build system whose project files are C++";
    homepage = "https://forgejo.catcrafts.net/Catcrafts/Crafter.Build";
    license = lib.licenses.lgpl3Only;
    mainProgram = "crafter-build";
    platforms = lib.platforms.linux;
  };
})
