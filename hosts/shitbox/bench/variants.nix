/**
  QEMU variants of the Windows VM, for `vmagent bench --variants`.

  Each is the live shitbox configuration plus one module, reduced to the
  qemuvm config its unit would start from. Build:

  ```
  pynix build --file hosts/shitbox/bench/variants.nix --print-out-paths
  ```
*/
let
  shitbox = (import ../../..).shitbox;
  inherit (shitbox) pkgs;
  config =
    module:
    (shitbox.extendModules { modules = [ module ]; })
    .config.systemd.services.qemuvm-win11.environment.QEMUVM_CONFIG;
in
pkgs.writeText "qemuvm-win11-variants.json" (
  builtins.toJSON {
    # Not `config { }` yet: its 2 MiB hugepages fail to allocate once host
    # memory fragments, and a start that fails stops the whole matrix.
    no-hugepages = config { services.qemuvm.vms.win11.hugepages = false; };
  }
)
