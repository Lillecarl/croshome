/**
  Waydroid's Wayland client, the hwcomposer HAL.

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
  patches ? [ ],
}:
let
  # hwcomposer as of the 2026-10-22 vendor images.
  src = fetchFromGitHub {
    owner = "waydroid";
    repo = "android_hardware_waydroid";
    rev = "5af0c114a19fc916de837ad553524cd2aade2719";
    hash = "sha256-61XokAam/jgPWpDAmJFvYuiYpzREgbDbScFpfrH5MM4=";
  };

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
      extra = [ ./wayland-protocols-xdg-activation.patch ];
    };
    "system/core" = waydroidPatched "system/core" {
      name = "0004-libsync-Add-sw_sync-symbols-to-map.patch";
      hash = "sha256-Zgn01YAMfEXl5xjwEOkCROBEdibddmsV+bP2xuQReRs=";
    };
    "hardware/waydroid" = applyPatches {
      name = "waydroid-hardware";
      inherit src patches;
    };
  };

  meta = {
    description = "Wayland client of Waydroid's Android";
    platforms = [ "x86_64-linux" ];
  };
}
