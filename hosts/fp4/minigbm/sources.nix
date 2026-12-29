# One fixed-output fetch per AOSP project the gralloc needs. pins.json holds the
# commits of tag android-13.0.0_r75: TQ3A.230901.001, the build the phone's
# vendor image reports.
{ lib, fetchgit }:
lib.mapAttrs (
  path: pin:
  fetchgit {
    name = "aosp13-" + lib.replaceStrings [ "/" "." ] [ "-" "_" ] path;
    inherit (pin) url rev hash;
  }
) (lib.importJSON ./pins.json)
