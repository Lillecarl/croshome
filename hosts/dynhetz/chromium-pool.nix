# Domicile's Chromium goes to the big machine of its system. All else builds where it does today, a Chromium without domicile's
# patches too. A name alone is not enough: anybody can give a small derivation the name of a large one.
#
# These are the names in ~/Code/domicile/nix/native.nix and engine-prepared.nix.
#
# Each engine gets the tree of its last build from the pool's bucket. A command adds the tree of its branch:
#   --option pynixd-rule '{ labels, ... }: if labels ? engine then { sandbox.tree.to = "BRANCH"; } else { }'
# The older recipe (`cached = true`) asks for its tree itself. No branch of ours uses it now; a checkout that still does
# builds in the same pools, and not on this host.
{ drv, lib }:
let
  pools = {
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
# An engine under a name that is not above would compile on this host, for an hour or more.
if chromium && has "impureCacheKey" && !engine then
  throw "${drv.name} is a build of Domicile's engine, but no rented machine takes the pname '${drv.pname}': use domicile-engine-build"
else if !(pools ? ${drv.system} && chromium && engine) then
  { }
else
  { pool.name = pools.${drv.system}; }
  // lib.optionalAttrs oneDerivation {
    sandbox.plugins = [ "impure-cache" ];
    labels.engine = true;
  }
