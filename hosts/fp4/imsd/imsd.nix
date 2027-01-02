{
  lib,
  stdenv,
  fetchgit,
  crafter-build,
  pkg-config,
  makeBinaryWrapper,
  patchelf,
  glib,
  opencore-amr,
  vo-amrwbenc,
  modemmanager,
  libqmi,
  iproute2,
  pipewire,
  systemd,
  coreutils,
  gnused,
  gnugrep,
  gawk,
  python3,
  # FP4: Snapdragon 750G, Cortex-A77 and Cortex-A55 (ARMv8.2-A).
  march ? "armv8.2-a",
  mtune ? "cortex-a55",
}:

let
  products = [
    "default"
    "media"
    "pcscf"
    "dialerd"
    "ofonod"
  ];

  # ims-pdn-up.sh, imsd-handover.sh and imsd-ofono-restart-calls.sh.
  scriptPath = lib.makeBinPath [
    coreutils
    gnused
    gnugrep
    gawk
    modemmanager
    libqmi
    iproute2
    systemd
  ];

  # imsd execvp's ip, qmicli, mmcli and loginctl.
  daemonPath = lib.makeBinPath [
    iproute2
    libqmi
    modemmanager
    systemd
  ];
in
stdenv.mkDerivation (finalAttrs: {
  pname = "imsd";
  version = "1.2.7";
  __structuredAttrs = true;
  strictDeps = true;

  # The forge serves no archives (404), so fetchFromForgejo cannot be used.
  src = fetchgit {
    url = "https://forgejo.catcrafts.net/Catcrafts/imsd.git";
    rev = "c3b7d01d433b5aca7e50cc5468dc11cd5646c44c";
    hash = "sha256-jeIOOb+bBZhx7dwZd9vGPQsSPvfNCep1gHp8UUb0eZQ=";
  };

  # imsd-media ran its PipeWire helpers through `sudo -u`, which forks and
  # stays in between: its SIGKILL hit sudo and left pw-record recording the
  # mic after the call (two orphans on fp4, 2026-12-31). The child now takes
  # the session's account itself and execs the helper.
  patches = [
    ./imsd-media-run-helpers-as-the-session.patch
    ./imsd-media-restart-pw-record.patch
    ./imsd-national-numbers-phone-context.patch
    ./imsd-set-muted.patch
    # ../../../docs/fp4-imsd-call-recording.md
    ./imsd-set-recording.patch
    # call-waiting-design.md, stage 0: what the network puts in a second INVITE.
    ./imsd-dump-waiting-invite.patch
    # call-waiting-design.md, stage 1: the second call waits.
    ./imsd-call-waiting.patch
    # stage 2: hold, resume, far-end hold, HoldAndAccept.
    ./imsd-call-waiting-hold.patch
  ];

  nativeBuildInputs = [
    crafter-build
    pkg-config
    makeBinaryWrapper
    patchelf
  ];

  buildInputs = [ glib ];

  # _FORTIFY_SOURCE turns printf and friends into internal-linkage inlines,
  # which libc++'s std.cppm cannot export.
  hardeningDisable = [
    "fortify"
    "fortify3"
  ];

  env = {
    CRAFTER_BUILD_MARCH = march;
    CRAFTER_BUILD_MTUNE = mtune;
  };

  postPatch = ''
    substituteInPlace implementations/main.cpp \
      --replace-fail '"/usr/libexec/imsd-media"' "\"$out/libexec/imsd-media\""
    substituteInPlace packaging/ims-pdn-up.sh \
      --replace-fail '/usr/libexec/imsd-pcscf' "$out/libexec/imsd-pcscf"
    substituteInPlace packaging/imsd.service \
      --replace-fail /usr/libexec/ "$out/libexec/" \
      --replace-fail /usr/bin/ "$out/bin/"
    substituteInPlace packaging/imsd-ofonod.service \
      --replace-fail /usr/libexec/ "$out/libexec/" \
      --replace-fail /usr/bin/ "$out/bin/"
    substituteInPlace packaging/imsd-dialerd.desktop \
      --replace-fail /usr/bin/ "$out/bin/"
  '';

  # crafter-build keeps its std and Crafter.Build module cache under
  # $XDG_CACHE_HOME/crafter.build.
  preBuild = ''
    export XDG_CACHE_HOME=$TMPDIR/cache
  '';

  buildPhase = ''
    runHook preBuild
  ''
  + lib.concatMapStrings (
    product:
    if product == "default" then
      "crafter-build\n"
    else
      "crafter-build -- --product=${product}\n"
  ) products
  + ''
    runHook postBuild
  '';

  doCheck = true;
  nativeCheckInputs = [ (python3.withPackages (p: [ p.pytest ])) ];
  checkPhase = ''
    runHook preCheck
    crafter-build test
    # imsd-media's own selftest and the recording helper: nothing runs
    # either in `crafter-build test`
    IMSD_MEDIA=$PWD/$(echo bin/imsd-media-*/imsd-media) \
      python3 -m pytest -q -p no:cacheprovider ${./test_record_helper.py}
    runHook postCheck
  '';

  installPhase = ''
    runHook preInstall
    bin() { echo bin/$1-*/$1; }

    install -Dm755 $(bin imsd) $out/bin/imsd
    install -Dm755 $(bin imsd-dialerd) $out/bin/imsd-dialerd
    install -Dm755 $(bin imsd-ofonod) $out/bin/imsd-ofonod
    install -Dm755 $(bin imsd-media) $out/libexec/imsd-media
    install -Dm755 $(bin imsd-pcscf) $out/libexec/imsd-pcscf

    cd packaging
    install -Dm755 ims-pdn-up.sh imsd-handover.sh imsd-ofono-restart-calls.sh -t $out/libexec
    install -Dm644 imsd.service imsd-ofonod.service -t $out/lib/systemd/system
    install -Dm644 80-imsd.preset 80-imsd-ofono.preset -t $out/lib/systemd/system-preset
    install -Dm644 imsd-dialerd.desktop -t $out/etc/xdg/autostart
    install -Dm644 net.catcrafts.IMS1.conf -t $out/share/dbus-1/system.d
    install -Dm644 org.ofono.conf $out/share/dbus-1/system.d/imsd-ofono.conf
    install -Dm644 net.catcrafts.IMS1.policy -t $out/share/polkit-1/actions
    install -Dm644 90_imsd-ofono.gschema.override -t $out/share/glib-2.0/schemas
    cd ..

    # crafter-build links libc++ through an rpath into its toolchain prefix,
    # which would pull all of clang and LLVM into the closure.
    toolchainLib=${crafter-build.toolchain}/lib
    libcxxLib=${lib.getLib crafter-build.libcxx}/lib
    for f in $out/bin/* $out/libexec/imsd-media $out/libexec/imsd-pcscf; do
      rpath=$(patchelf --print-rpath "$f")
      patchelf --set-rpath "''${rpath//"$toolchainLib"/"$libcxxLib"}" "$f"
    done

    runHook postInstall
  '';

  # imsd-media dlopen's the AMR codecs by soname and execvp's pw-record and
  # pw-play.
  postFixup = ''
    patchelf --add-rpath ${
      lib.makeLibraryPath [
        opencore-amr
        vo-amrwbenc
      ]
    } $out/libexec/imsd-media
    wrapProgram $out/libexec/imsd-media --prefix PATH : ${lib.makeBinPath [ pipewire ]}
    wrapProgram $out/bin/imsd --prefix PATH : ${daemonPath}
    for s in ims-pdn-up.sh imsd-handover.sh imsd-ofono-restart-calls.sh; do
      wrapProgram $out/libexec/$s --prefix PATH : ${scriptPath}
    done
  '';

  passthru = { inherit crafter-build; };

  meta = {
    description = "Userspace IMS/VoLTE daemon for mainline Linux phones";
    homepage = "https://forgejo.catcrafts.net/Catcrafts/imsd";
    license = lib.licenses.gpl3Only;
    mainProgram = "imsd";
    platforms = lib.platforms.linux;
  };
})
