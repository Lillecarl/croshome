# Domicile's Chromium goes to the big machine of its system. All else builds where it does today, a Chromium without domicile's
# patches too. A name alone is not enough: anybody can give a small derivation the name of a large one.
#
# These are the names in ~/Code/domicile/nix/native.nix and engine-prepared.nix.
{ drv, lib }:
let
  pools = {
    aarch64-linux = "aws-arm-big";
    x86_64-linux = "aws-x86-big";
  };
  has = attr: lib.elem attr drv.attrs;
  needs = feature: lib.elem feature drv.features;
  # nixpkgs' recipe for Chromium, whatever its name is.
  chromium = needs "big-parallel" && has "gnFlags" && has "llvmCcAndBintools";
  engine =
    {
      # It alone gets the tree that ninja keeps between builds. The derivation names its tree with a key, which
      # covers the prepared source and the build inputs.
      domicile-engine-build-cached = needs "impure-cache" && has "impureCacheKey";
      # The same build from nothing.
      domicile-engine-build = has "buildTargets";
      domicile-engine-build-layered = has "buildTargets";
      # Its source tree. Built elsewhere, all of it travels to the machine first.
      chromium-prepared = true;
    }
    .${drv.pname} or false;
in
lib.optionalAttrs (pools ? ${drv.system} && chromium && engine) {
  pool.name = pools.${drv.system};
}
