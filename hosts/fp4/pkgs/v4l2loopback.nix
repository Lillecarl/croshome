/**
  v4l2loopback for a Mobile NixOS kernel.

  nixpkgs' v4l2loopback builds against `kernel.dev`, which Mobile NixOS's
  kernel builder does not make. This reruns that kernel's own unpack, patch
  and configure phases, so the module sees the same source, `.config` and
  compiler, then builds only the module. The kernel has no MODVERSIONS and
  no module signing, so no `Module.symvers` is needed: symbols resolve by
  name at load.
*/
{
  kernel,
  v4l2loopback,
}:

kernel.overrideAttrs (old: {
  # Only `name`: a new `version` over the kernel's `src` draws nixpkgs'
  # warning about overriding a version without its source.
  name = "v4l2loopback-${v4l2loopback.version}-${kernel.modDirVersion}";

  buildFlags = [ ];
  # The builder's combined build and install runs its build hooks here.
  preInstall = "";
  postInstall = "";
  installTargets = [ ];

  buildPhase = ''
    runHook preBuild
    cp -r ${v4l2loopback.src} $NIX_BUILD_TOP/v4l2loopback
    chmod -R u+w $NIX_BUILD_TOP/v4l2loopback
    patch -d $NIX_BUILD_TOP/v4l2loopback -p1 < ${../patches/v4l2loopback-mjpeg-two-bytes-a-pixel.patch}
    make -C .. $makeFlags "''${makeFlagsArray[@]}" modules_prepare
    make -C .. $makeFlags "''${makeFlagsArray[@]}" \
      M=$NIX_BUILD_TOP/v4l2loopback KBUILD_MODPOST_WARN=1 modules
    runHook postBuild
  '';

  installPhase = ''
    install -Dm444 $NIX_BUILD_TOP/v4l2loopback/v4l2loopback.ko \
      $out/lib/modules/${kernel.modDirVersion}/extra/v4l2loopback.ko
  '';

  passthru = (old.passthru or { }) // {
    inherit (v4l2loopback) version;
  };
})
