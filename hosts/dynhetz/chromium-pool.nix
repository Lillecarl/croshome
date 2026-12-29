# Only Chromium goes to the big machine. All else builds where it does today.
{ drv, lib }:
let
  chromium = [
    # nixpkgs' browser; `chromium` itself is a small wrapper around it.
    "chromium-unwrapped"
    # The same source with domicile's patches (~/Code/domicile/nix/native.nix).
    "domicile-engine-build"
    "domicile-engine-build-cached"
    "domicile-engine-build-layered"
    # Its source tree. Built elsewhere, all of it travels to the machine first.
    "chromium-prepared"
  ];
in
lib.optionalAttrs (drv.system == "aarch64-linux" && lib.elem drv.pname chromium) {
  pool.name = "aws-arm-big";
}
