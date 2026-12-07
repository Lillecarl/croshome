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
  # `args` with the -cpu value and the PIT policy replaced.
  withCpu = cpu: pit: {
    services.qemuvm.vms.win11.args = lib.mkForce (
      map (
        arg:
        if lib.hasPrefix "host," arg then
          cpu
        else if lib.hasPrefix "kvm-pit.lost_tick_policy=" arg then
          "kvm-pit.lost_tick_policy=${pit}"
        else
          arg
      ) baseArgs
    );
  };
  # QEMU's hyperv.rst calls hv-passthrough development-only. This is the
  # useful set: no hv-reset (QEMU advises against it), nothing nested-only.
  hv = [
    "hv-relaxed=on"
    "hv-spinlocks=0x1fff"
    "hv-vpindex=on"
    "hv-runtime=on"
    "hv-time=on"
    "hv-synic=on"
    "hv-stimer=on"
    "hv-stimer-direct=on"
    "hv-frequencies=on"
    "hv-tlbflush=on"
    "hv-tlbflush-ext=on"
    "hv-ipi=on"
    "hv-xmm-input=on"
    # Safe only because each guest core is pinned to a real SMT pair.
    "hv-no-nonarch-coresharing=on"
  ];
  cpu = flags: lib.concatStringsSep "," ([ "host,migratable=off,topoext=on" ] ++ flags ++ hv);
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
    hv-explicit = config [
      noHugepages
      (withCpu (cpu [
        "svm=on"
        "kvm-hint-dedicated=on"
        "kvm-poll-control=on"
        "hv-vapic=on"
      ]) "delay")
    ];
    # Needs kvm_amd loaded with avic=1, which nothing sets yet: reload it
    # with the VM stopped. Each change here removes an AVIC inhibitor: guest
    # x2APIC (Zen 3 has no x2AVIC), PIT re-injection, a nested guest, and
    # AutoEOI (hv-avic replaces hv-vapic, which forces EOI exits).
    avic = config [
      noHugepages
      (withCpu (cpu [
        "svm=off"
        "-x2apic"
        "kvm-hint-dedicated=on"
        "kvm-poll-control=on"
        "hv-avic=on"
      ]) "discard")
    ];
  }
)
