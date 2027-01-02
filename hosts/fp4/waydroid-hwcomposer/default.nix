/**
  Waydroid's Wayland client, the hwcomposer HAL.

  `source` is Lillecarl/android_hardware_waydroid at `octopus-good`: upstream's lineage-20 with
  each change of ours, and the upstream PRs we build on, as a lane joined by one octopus merge.
  Each lane goes upstream as its own PR.

  `arch` is "arm64" for the phone and "x86_64" for the guest in `tests/waydroid`.
*/
{
  lib,
  aosp,
  applyPatches,
  fetchFromGitHub,
  minigbm,
  arch ? "arm64",
  # Not `src`: callPackage would pass nixpkgs' top-level `src`, a throwing alias
  source ? fetchFromGitHub {
    owner = "Lillecarl";
    repo = "android_hardware_waydroid";
    rev = "cde392826931fb844a97b18026b2b00410e199be";
    hash = "sha256-Hr6Q/cocCxwNJeFWev/oDe0E8pwwwD+9Kuspwue5am8=";
  },
  patches ? [ ],
}:
let

  # Lillecarl/android_vendor_waydroid at `octopus-good`: upstream's lineage-20 plus our lanes
  # (xdg-activation, xdg-shell-v7, refresh-cap), each one upstream PR.
  vendor = fetchFromGitHub {
    owner = "Lillecarl";
    repo = "android_vendor_waydroid";
    rev = "323b6d8db824d614e72c3347deaa93576d0a9d2e";
    hash = "sha256-0sf64RyAwYl+9UjmBUAu/953kCtnPA6dLRq7+fiIStg=";
  };

  # An AOSP project with the named base-patches-33 patches of the vendor tree that hwcomposer needs.
  waydroidPatched =
    path: names:
    applyPatches {
      name = "aosp13-${lib.replaceStrings [ "/" ] [ "-" ] path}-waydroid";
      src = aosp.sources.${path};
      patches = map (name: "${vendor}/waydroid-patches/base-patches-33/${path}/${name}") names;
    };
in
aosp.buildModules {
  pname = "waydroid-hwcomposer-${arch}";
  version = "0-unstable-2026-10-19";
  inherit arch;

  modules = [ "hwcomposer.waydroid" ];
  installed = [
    "lib/hw/hwcomposer.waydroid.so"
    "lib64/hw/hwcomposer.waydroid.so"
    # The composer links task@1.1 (#95); Waydroid's vendor image ships only 1.0
    "lib/vendor.waydroid.task@1.1.so"
    "lib64/vendor.waydroid.task@1.1.so"
  ];

  projects = [
    "external/expat"
    "external/libffi"
    "external/libxkbcommon"
    "external/libxml2"
    "external/wayland"
  ];
  replace = {
    "external/libdrm" = minigbm.libdrm;
    "external/minigbm" = minigbm.minigbm;
    "external/wayland-protocols" = waydroidPatched "external/wayland-protocols" [
      "0001-staging-Add-fractional-scale.patch"
      "0002-staging-Add-xdg-activation.patch"
      "0003-stable-Update-xdg-shell-to-version-7.patch"
    ];
    "system/core" = waydroidPatched "system/core" [ "0004-libsync-Add-sw_sync-symbols-to-map.patch" ];
    # The image's hwbinder IBinder carries an extra virtual (isHostHwBinder). A HIDL stub built
    # without it calls the wrong vtable slot and SEGVs on its first incoming call.
    "system/libhwbinder" = waydroidPatched "system/libhwbinder" [
      "0001-hwbinder-Add-support-for-host_hwbinder-driver.patch"
      "0002-Never-set-FLAT_BINDER_FLAG_TXN_SECURITY_CTX-flag.patch"
    ];
    "system/libhidl" = waydroidPatched "system/libhidl" [
      "0001-ServiceManagement-Use-host_hwbinder-if-available.patch"
      "0002-Select-host_hwbinder-by-passing-argument-instead-of-.patch"
      "0003-Don-t-wait-for-host-hwbinder.patch"
      "0004-Always-re-new-ServiceManager.patch"
      "0005-Fix-ABI-breakage-headers.patch"
      "0006-libhidl-Add-vendor_extra-to-passthrough-paths.patch"
      "0007-Always-pass-useHostHwBinder-to-modified-methods-that.patch"
      "0008-Add-support-for-host-hals-whitelist.patch"
    ];
    "hardware/waydroid" = applyPatches {
      name = "waydroid-hardware";
      src = source;
      inherit patches;
    };
  };

  meta = {
    description = "Wayland client of Waydroid's Android";
    platforms = [ "x86_64-linux" ];
  };
}
