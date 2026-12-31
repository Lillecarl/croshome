# Domicile's Chromium goes to the big machine of its system. All else builds where it does today, a Chromium without domicile's
# patches too. A name alone is not enough: anybody can give a small derivation the name of a large one.
#
# These are the names in ~/Code/domicile/nix/native.nix and engine-prepared.nix.
#
# Two recipes are in use. The older one asks for its cache itself (`cached = true`) and goes to the pools with a volume.
# The one derivation that names a tree and asks for nothing goes to the pools with a bucket, and gets the tree here. A
# command adds the tree of its branch:
#   --option pynixd-rule '{ labels, ... }: if labels ? engine then { sandbox.tree.to = "BRANCH"; } else { }'
{ drv, lib }:
let
  pools = {
    aarch64-linux = "aws-arm-big";
    x86_64-linux = "aws-x86-big";
  };
  bucketPools = {
    aarch64-linux = "aws-arm-big-s3";
    x86_64-linux = "aws-x86-big-s3";
  };
  has = attr: lib.elem attr drv.attrs;
  needs = feature: lib.elem feature drv.features;
  # nixpkgs' recipe for Chromium, whatever its name is.
  chromium = needs "big-parallel" && has "gnFlags" && has "llvmCcAndBintools";
  # The older recipe has the key only in `domicile-engine-build-cached`.
  oneDerivation = drv.pname == "domicile-engine-build" && has "impureCacheKey";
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
if !(pools ? ${drv.system} && chromium && engine) then
  { }
else if oneDerivation then
  {
    pool.name = bucketPools.${drv.system};
    sandbox.plugins = [ "impure-cache" ];
    labels.engine = true;
  }
else
  { pool.name = pools.${drv.system}; }
