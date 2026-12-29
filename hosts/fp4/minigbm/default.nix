/**
  Waydroid's minigbm gralloc for the FP4, with waydroid/android_external_minigbm#4 applied: Android's camera
  preview is YV12, and the stock gralloc gives EGL one of its three planes, so SurfaceFlinger draws it black.

  `vendor` holds the built files, laid out as under the phone's /vendor.
*/
{ pkgs, aosp }:
let
  inherit (pkgs) fetchFromGitHub fetchurl runCommand;

  # The PR's head against the base Waydroid's lineage-20 vendor image builds from.
  minigbmPatch = fetchurl {
    name = "minigbm-pr4.diff";
    url = "https://github.com/waydroid/android_external_minigbm/compare/e5a7769a4892cd1b6c61c56a8bedfc9b93584704...775174f88f242e27577cc5ebc52d39996258f563.diff";
    hash = "sha256-Q2/poWhqfqrPSM4x7Vju9qm45XJ6sKXux81SbDg26So=";
  };

  gbmHeader = fetchurl {
    url = "https://raw.githubusercontent.com/waydroid/android_external_mesa3d/a6685db972baaa1484b91bffdd9e9dc07942fd9f/src/gbm/main/gbm.h";
    hash = "sha256-lfO0pu5RdcfMXUc2jU77EABj/knlpvWxkDCsLO7XO4E=";
  };

  # The vendor image the phone runs. Its libgbm_mesa is byte for byte the phone's.
  vendorZip = fetchurl {
    name = "waydroid-vendor-20261022.zip";
    url = "https://downloads.sourceforge.net/project/waydroid/images/vendor/waydroid_arm64/lineage-20.0-20261022-MAINLINE-waydroid_arm64-vendor.zip";
    hash = "sha256-idX7mlyXetzJ/HdVSD03YsOXuchXlST50d8FK1HIP7M=";
  };

  libgbm =
    runCommand "waydroid-libgbm-mesa"
      {
        nativeBuildInputs = [
          pkgs.unzip
          pkgs.e2fsprogs
        ];
      }
      ''
        unzip -q ${vendorZip} vendor.img
        mkdir -p $out/lib $out/lib64 $out/include
        for lib in lib lib64; do
          debugfs -R "dump /$lib/libgbm_mesa.so $out/$lib/libgbm_mesa.so" vendor.img
          test -s $out/$lib/libgbm_mesa.so
        done
        cp ${gbmHeader} $out/include/gbm.h
        cp ${./build/gbm.bp} $out/Android.bp
      '';

  minigbm = pkgs.applyPatches {
    name = "waydroid-minigbm-src";
    src = fetchFromGitHub {
      owner = "waydroid";
      repo = "android_external_minigbm";
      rev = "e5a7769a4892cd1b6c61c56a8bedfc9b93584704";
      hash = "sha256-+A/eA6Bz45HvudQri9ItBBopb4B6OAmPuWjA1/SbD3Y=";
    };
    patches = [ minigbmPatch ];
    # libgbm_mesa_wrapper is an Android.mk module behind a Mesa board flag. As
    # a Soong module it links the phone's own libgbm_mesa, and the tree needs no Mesa.
    postPatch = ''
      rm gbm_mesa_driver/Android.mk
      cat ${./build/wrapper.bp} >> gbm_mesa_driver/Android.bp
    '';
  };

  libdrm = fetchFromGitHub {
    owner = "waydroid";
    repo = "android_external_libdrm";
    rev = "6bfcfc725fbe0ece0918535556d61ee567b1ffff";
    hash = "sha256-K+iO57YZ9v8hnHV8gaDw6XxuzYNqsdFx4sFo/uAzcFA=";
  };
in
{
  inherit libdrm libgbm minigbm;

  vendor = aosp.buildModules {
    pname = "waydroid-minigbm-vendor";
    version = "0-unstable-2026-12-17";

    modules = [
      "libminigbm_gralloc_gbm_mesa"
      "android.hardware.graphics.allocator@4.0-service.minigbm_gbm_mesa"
      "android.hardware.graphics.mapper@4.0-impl.minigbm_gbm_mesa"
      "gralloc.minigbm_gbm_mesa"
      "libgbm_mesa_wrapper"
    ];
    installed = [
      "bin/hw/android.hardware.graphics.allocator@4.0-service.minigbm_gbm_mesa"
      "etc/init/android.hardware.graphics.allocator@4.0-service.minigbm_gbm_mesa.rc"
    ]
    ++
      pkgs.lib.concatMap
        (lib: [
          "${lib}/libgbm_mesa_wrapper.so"
          "${lib}/libminigbm_gralloc_gbm_mesa.so"
          "${lib}/hw/android.hardware.graphics.mapper@4.0-impl.minigbm_gbm_mesa.so"
          "${lib}/hw/gralloc.minigbm_gbm_mesa.so"
        ])
        [
          "lib"
          "lib64"
        ];

    replace = {
      "external/libdrm" = libdrm;
      "external/minigbm" = minigbm;
      "prebuilts/waydroid-gbm" = libgbm;
    };
  };
}
