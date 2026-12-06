/**
  QEMU variants of the Windows VM, for `vmagent bench --variants`.

  Each is the live shitbox configuration plus modules, reduced to the
  qemuvm config its unit would start from. Build:

  ```
  pynix build --file hosts/shitbox/bench/variants.nix --print-out-paths
  ```
*/
let
  shitbox = (import ../../..).shitbox;
  inherit (shitbox) pkgs;
  inherit (pkgs) lib;
  baseArgs = shitbox.config.services.qemuvm.vms.win11.args;
  config =
    modules:
    (shitbox.extendModules { inherit modules; })
    .config.systemd.services.qemuvm-win11.environment.QEMUVM_CONFIG;
  # Not the base config yet: its 2 MiB hugepages fail to allocate once host
  # memory fragments, and a start that fails stops the whole matrix.
  noHugepages = {
    services.qemuvm.vms.win11.hugepages = false;
  };
  # Before fromJSON, which refuses strings that refer to store paths.
  isDisk = arg: lib.hasInfix ''"driver":"virtio-blk-pci"'' arg;
  # `args` with `f` applied to the virtio disk's JSON, and `extra` added.
  withDisk = f: extra: {
    services.qemuvm.vms.win11.args = lib.mkForce (
      extra ++ map (arg: if isDisk arg then builtins.toJSON (f (builtins.fromJSON arg)) else arg) baseArgs
    );
  };
in
pkgs.writeText "qemuvm-win11-variants.json" (
  builtins.toJSON {
    no-hugepages = config [ noHugepages ];
    # The disk's requests on their own thread, off QEMU's main loop.
    iothread = config [
      noHugepages
      (withDisk (d: d // { iothread = "io0"; }) [
        "-object"
        "iothread,id=io0"
      ])
    ];
  }
)
