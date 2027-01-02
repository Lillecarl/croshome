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
  fetchurl,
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

  # An AOSP project with the one patch of Waydroid's that hwcomposer needs,
  # then `extra`, our own patches on top of it.
  waydroidPatched =
    path:
    {
      name,
      hash,
      extra ? [ ],
    }:
    applyPatches {
      name = "aosp13-${lib.replaceStrings [ "/" ] [ "-" ] path}-waydroid";
      src = aosp.sources.${path};
      patches = [
        (fetchurl {
          url = "https://raw.githubusercontent.com/waydroid/android_vendor_waydroid/bc829a2a5bb5158b0a159bba2015936a672cb96f/waydroid-patches/base-patches-33/${path}/${name}";
          inherit hash;
        })
      ]
      ++ extra;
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
    "external/wayland-protocols" = waydroidPatched "external/wayland-protocols" {
      name = "0001-staging-Add-fractional-scale.patch";
      hash = "sha256-svoLStuuIVryBBKc8ymogI2cspQlLXUyFxbqDiH0PV0=";
      extra = [
        ./wayland-protocols-xdg-activation.patch
        ./wayland-protocols-xdg-shell-v7.patch
      ];
    };
    "system/core" = waydroidPatched "system/core" {
      name = "0004-libsync-Add-sw_sync-symbols-to-map.patch";
      hash = "sha256-Zgn01YAMfEXl5xjwEOkCROBEdibddmsV+bP2xuQReRs=";
    };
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
