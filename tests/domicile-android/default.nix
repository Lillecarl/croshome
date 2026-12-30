/*
  The phone's desk with Android in it: Domicile, the phone shell and
  Waydroid with our hwcomposer and keyboard, under a finger.

    nix build --file . tests.domicile-android             # the verdict
    vivarium up tests.domicile-android --name android     # keeps Android's data
    vivarium run tests.domicile-android-gpu --out DIR     # by hand: on the host's GPU

  The guest and its helpers are domicile-svelte's `vmTests.phone`, on the
  vivarium that it locks. Domicile and the shell are the phone's own.
*/
{
  inputs,
  waydroid,
  gpu ? false,
}:
let
  svelte = import inputs.domicile-svelte {
    inputs = (import "${inputs.domicile-svelte}/nix/compat.nix").inputs // {
      inherit (inputs) domicile;
    };
  };
in
svelte.vmTests.phone.extend {
  modules = [
    (
      { lib, ... }:
      {
        name = lib.mkForce "domicile-android";
        pythonPath = [ ../waydroid/lib ];
        phases.phone.script = lib.mkForce ../domicile-android.py;
        nodes.phone = {
          imports = [
            (import ../waydroid/android.nix { inherit waydroid; })
            ./guest.nix
          ];
          vivarium.display.gpu = gpu;
          testDesk.shell = lib.mkForce ../../hosts/fp4/domicile-shell.js;
        };
      }
    )
  ];
}
