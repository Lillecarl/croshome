# QEMU VMs with VFIO passthrough, each a systemd unit run by pkgs/qemuvm.
# No libvirt: the whole QEMU command line comes from here.
#
# The module owns the backends: firmware, RAM, QMP, swtpm, passt and
# virtiofsd, with fixed ids. The host's `args` owns the guest hardware and
# refers to them:
#
#   -machine <type>,...   merged by QEMU with the module's pflash and RAM
#   -device tpm-crb,tpmdev=tpm0
#   -device virtio-net-pci,netdev=net0,...
#   -device vhost-user-fs-pci,chardev=fs-<share>,tag=...,...
#   -device virtio-serial-pci,id=vserial0,...   when serialPorts is set
{
  config,
  lib,
  pkgs,
  ...
}:
let
  inherit (lib) mkOption types;
  cfg = config.services.qemuvm;
  json = pkgs.formats.json { };
  glassVms = lib.filter (each: each.value.lookingGlass.enable) (lib.mapAttrsToList lib.nameValuePair cfg.vms);
  glass = lib.findFirst (_: true) null glassVms;

  usbDevice = types.submodule {
    options = {
      vendor = mkOption { type = types.strMatching "[0-9a-f]{4}"; };
      product = mkOption { type = types.strMatching "[0-9a-f]{4}"; };
    };
  };

  vmModule =
    { name, ... }:
    {
      options = {
        user = mkOption {
          type = types.str;
          description = "QEMU and its helpers run as this user, who may also start and stop the unit.";
        };
        package = mkOption {
          type = types.package;
          default = pkgs.qemu_kvm;
          defaultText = lib.literalExpression "pkgs.qemu_kvm";
        };
        memoryMiB = mkOption { type = types.ints.positive; };
        hugepages = mkOption {
          type = types.bool;
          default = true;
          description = "Back RAM with 2 MiB hugepages, allocated at each start and freed after.";
        };
        args = mkOption {
          type = types.listOf types.str;
          description = "The guest hardware: machine type, CPU, buses and devices.";
        };
        environment = mkOption {
          type = types.attrsOf types.str;
          default = { };
          description = "For QEMU and the helpers. The PipeWire audio backend reads XDG_RUNTIME_DIR.";
        };
        pci = mkOption {
          default = [ ];
          description = "Devices moved to vfio-pci at each start.";
          type = types.listOf (
            types.submodule {
              options = {
                address = mkOption { type = types.str; };
                hostDriver = mkOption {
                  type = types.nullOr types.str;
                  default = null;
                  description = "The driver it goes back to after a stop. Null keeps it on vfio-pci.";
                };
              };
            }
          );
        };
        devices = mkOption {
          type = types.listOf types.str;
          default = [ ];
          description = "Block devices given to `user` at each start.";
        };
        usb = mkOption {
          type = types.listOf usbDevice;
          default = [ ];
          description = "USB devices `user` may open, so QMP can hot-plug them as usb-host.";
        };
        stopUnits = mkOption {
          type = types.listOf types.str;
          default = [ ];
          description = "Stopped before the PCI devices move to vfio-pci, started after they return.";
        };
        holders = mkOption {
          type = types.listOf types.str;
          default = [ ];
          description = "Path prefixes. A start is refused while any process holds one open.";
        };
        vcpuPins = mkOption {
          type = types.listOf types.int;
          default = [ ];
          description = "Host CPU of each vCPU, by vCPU index.";
        };
        emulatorCpus = mkOption {
          type = types.listOf types.int;
          default = [ ];
          description = "Host CPUs for every other QEMU thread and the helpers.";
        };
        hostCpus = mkOption {
          type = types.str;
          default = "";
          description = "AllowedCPUs of `slices` while the VM runs. Empty leaves the host alone.";
        };
        allCpus = mkOption {
          type = types.str;
          default = "";
          description = "AllowedCPUs of `slices` after the VM stops.";
        };
        slices = mkOption {
          type = types.listOf types.str;
          default = [
            "init.scope"
            "system.slice"
            "user.slice"
          ];
        };
        firmware = {
          code = mkOption {
            type = types.path;
            default = pkgs.OVMFFull.firmware;
            defaultText = lib.literalExpression "pkgs.OVMFFull.firmware";
          };
          varsSeed = mkOption {
            type = types.str;
            default = pkgs.OVMFFull.variablesMs;
            defaultText = lib.literalExpression "pkgs.OVMFFull.variablesMs";
            description = "Copied to the state directory when the VM has no variables yet.";
          };
        };
        tpm = {
          enable = lib.mkEnableOption "an swtpm TPM 2.0, backend id tpm0";
          seed = mkOption {
            type = types.nullOr types.str;
            default = null;
            description = "A tpm2-00.permall to start from, such as libvirt's.";
          };
        };
        network = {
          enable = lib.mkEnableOption "user-mode networking through passt, netdev id net0";
          passtArgs = mkOption {
            type = types.listOf types.str;
            default = [ ];
            example = [
              "--tcp-ports"
              "47984-48010"
              "--pcap"
              "/run/qemuvm-win11/passt.pcap"
            ];
            description = "More passt arguments: port forwards, or a capture to debug the guest's network.";
          };
        };
        shares = mkOption {
          type = types.attrsOf types.str;
          default = { };
          description = "Directories shared through virtiofsd, by name; chardev id fs-<name>.";
        };
        serialPorts = mkOption {
          type = types.attrsOf types.str;
          default = { };
          example = {
            qga = "org.qemu.guest_agent.0";
          };
          description = ''
            virtio-serial ports by id, each the guest-side port name. The host
            end is the socket /run/qemuvm-<vm>/<id>.sock; Windows opens
            \\.\Global\<name>. The host's `args` must add the controller,
            virtio-serial-pci with id vserial0.
          '';
        };
        qmpClients = mkOption {
          type = types.listOf types.str;
          default = [ ];
          description = ''
            A QMP socket each, at /run/qemuvm-<vm>/<client>.qmp. QEMU serves one
            client per socket, and the launcher holds qmp.sock.
          '';
        };
        lookingGlass = {
          enable = lib.mkEnableOption ''
            an IVSHMEM device backed by the kvmfr module's /dev/kvmfr0, owned by
            `user`. The Looking Glass host app in the guest copies the GPU's
            frames into it, and looking-glass-client shows them on the host.
            Nothing needs the client: the guest runs the same without it'';
          sizeMiB = mkOption {
            type = types.ints.positive;
            default = 128;
            description = ''
              Frames up to 2560x1440 in HDR or 3840x2160 in SDR: Looking Glass
              needs width x height x bytes per pixel (4 SDR, 8 HDR) x 2, plus
              10 MiB, rounded up to a power of two.
            '';
          };
          bus = mkOption {
            type = types.str;
            default = "pcie.0";
            description = "The PCIe port the device sits on; a root port in `args`, or the root bus.";
          };
        };
        stopTimeout = mkOption {
          type = types.ints.positive;
          default = 180;
          description = "Seconds the guest gets to power down before systemd kills QEMU.";
        };
      };
    };

  runDir = name: "/run/qemuvm-${name}";
  stateDir = name: "/var/lib/qemuvm/${name}";
  toJSON = builtins.toJSON;

  helpers =
    name: vm:
    let
      run = runDir name;
      state = stateDir name;
    in
    lib.optional vm.tpm.enable {
      name = "swtpm";
      socket = "${run}/swtpm.sock";
      dirs = [ "${state}/tpm" ];
      argv = [
        (lib.getExe pkgs.swtpm)
        "socket"
        "--tpm2"
        "--tpmstate"
        "dir=${state}/tpm,mode=0600"
        "--ctrl"
        "type=unixio,path=${run}/swtpm.sock,mode=0600"
        "--terminate"
      ];
    }
    ++ lib.optional vm.network.enable {
      name = "passt";
      socket = "${run}/passt.sock";
      argv = [
        (lib.getExe pkgs.passt)
        "--foreground"
        "--one-off"
        "--quiet"
        "--socket"
        "${run}/passt.sock"
      ]
      ++ vm.network.passtArgs;
    }
    ++ lib.mapAttrsToList (share: dir: {
      name = "virtiofsd-${share}";
      socket = "${run}/fs-${share}.sock";
      argv = [
        (lib.getExe pkgs.virtiofsd)
        "--socket-path=${run}/fs-${share}.sock"
        "--shared-dir=${dir}"
        # Unprivileged: it runs as `user`, who owns what it shares.
        "--sandbox=none"
      ];
    }) vm.shares;

  qemuArgv =
    name: vm:
    let
      run = runDir name;
      state = stateDir name;
      bytes = vm.memoryMiB * 1024 * 1024;
    in
    [
      (lib.getExe' vm.package "qemu-system-x86_64")
      "-name"
      "guest=${name},debug-threads=on"
      # Paused until the launcher has pinned the vCPUs.
      "-S"
      "-no-user-config"
      "-nodefaults"
      "-display"
      "none"
      "-msg"
      "timestamp=on"
      "-accel"
      "kvm"
      "-qmp"
      "unix:${run}/qmp.sock,server=on,wait=off"
      "-blockdev"
      (toJSON {
        driver = "file";
        filename = "${vm.firmware.code}";
        node-name = "pflash0-file";
        read-only = true;
      })
      "-blockdev"
      (toJSON {
        driver = "raw";
        node-name = "pflash0";
        file = "pflash0-file";
        read-only = true;
      })
      "-blockdev"
      (toJSON {
        driver = "file";
        filename = "${state}/OVMF_VARS.fd";
        node-name = "pflash1-file";
      })
      "-blockdev"
      (toJSON {
        driver = "raw";
        node-name = "pflash1";
        file = "pflash1-file";
      })
      "-machine"
      "pflash0=pflash0,pflash1=pflash1,memory-backend=pc.ram"
      "-m"
      "${toString vm.memoryMiB}M"
      "-object"
      (toJSON (
        {
          qom-type = "memory-backend-memfd";
          id = "pc.ram";
          size = bytes;
          # virtiofs and Looking Glass need shared RAM, which rules out THP.
          share = true;
          prealloc = true;
        }
        // lib.optionalAttrs vm.hugepages {
          hugetlb = true;
          hugetlbsize = 2 * 1024 * 1024;
        }
      ))
      "-overcommit"
      "mem-lock=off"
      "-sandbox"
      "on,obsolete=deny,elevateprivileges=deny,spawn=deny,resourcecontrol=deny"
    ]
    ++ lib.concatMap (client: [
      "-chardev"
      "socket,id=qmp-${client},path=${run}/${client}.qmp,server=on,wait=off"
      "-object"
      (toJSON {
        qom-type = "monitor-qmp";
        id = "mon-${client}";
        chardev = "qmp-${client}";
      })
    ]) vm.qmpClients
    ++ lib.optionals vm.tpm.enable [
      "-chardev"
      "socket,id=chrtpm,path=${run}/swtpm.sock"
      "-tpmdev"
      "emulator,id=tpm0,chardev=chrtpm"
    ]
    ++ lib.optionals vm.network.enable [
      "-netdev"
      (toJSON {
        type = "stream";
        id = "net0";
        server = false;
        addr = {
          type = "unix";
          path = "${run}/passt.sock";
        };
      })
    ]
    ++ lib.concatMap (share: [
      "-chardev"
      "socket,id=fs-${share},path=${run}/fs-${share}.sock"
    ]) (lib.attrNames vm.shares)
    ++ vm.args
    # After `args`, and JSON: QEMU makes key=value devices before JSON ones
    # and each kind in order, and these need the host's vserial0.
    ++ lib.concatLists (
      lib.mapAttrsToList (id: port: [
        "-chardev"
        "socket,id=ser-${id},path=${run}/${id}.sock,server=on,wait=off"
        "-device"
        (toJSON {
          driver = "virtserialport";
          bus = "vserial0.0";
          chardev = "ser-${id}";
          name = port;
        })
      ]) vm.serialPorts
    );

  configFile =
    name: vm:
    json.generate "qemuvm-${name}.json" {
      inherit name;
      inherit (vm)
        user
        pci
        devices
        stopUnits
        holders
        vcpuPins
        emulatorCpus
        hostCpus
        allCpus
        slices
        ;
      stateDir = stateDir name;
      hugepages = if vm.hugepages then vm.memoryMiB / 2 else 0;
      seeds = [
        {
          path = "OVMF_VARS.fd";
          source = vm.firmware.varsSeed;
        }
      ]
      ++ lib.optional (vm.tpm.enable && vm.tpm.seed != null) {
        path = "tpm/tpm2-00.permall";
        source = vm.tpm.seed;
      };
      helpers = helpers name vm;
      qemu = qemuArgv name vm;
      # After every device, as it needs the host's root port. Without the
      # module loaded, as before a reboot into the kernel it is built for,
      # the VM starts without Looking Glass.
      optional = lib.optional vm.lookingGlass.enable {
        name = "looking-glass";
        path = "/dev/kvmfr0";
        args = [
          "-object"
          (toJSON {
            qom-type = "memory-backend-file";
            id = "looking-glass";
            mem-path = "/dev/kvmfr0";
            size = vm.lookingGlass.sizeMiB * 1024 * 1024;
            share = true;
          })
          "-device"
          (toJSON {
            driver = "ivshmem-plain";
            id = "looking-glass";
            memdev = "looking-glass";
            inherit (vm.lookingGlass) bus;
          })
        ];
      };
      qmp = "${runDir name}/qmp.sock";
    };

  unit =
    name: vm:
    let
      qemuvm = "${lib.getExe cfg.package} --verbose";
      file = configFile name vm;
    in
    {
      description = "QEMU VM ${name}";
      after = [ "network.target" ];
      # A switch must not shut Windows down; a changed unit waits for the next start.
      restartIfChanged = false;
      # systemctl, for prepare and release.
      path = [ config.systemd.package ];
      # `qemuvm variant set` overrides QEMUVM_CONFIG in a /run drop-in.
      environment = vm.environment // {
        QEMUVM_CONFIG = file;
      };
      serviceConfig = {
        User = vm.user;
        # `+`: prepare and release run as root, run as `user`.
        ExecStartPre = "+${qemuvm} prepare \${QEMUVM_CONFIG}";
        ExecStart = "${qemuvm} run \${QEMUVM_CONFIG}";
        ExecStopPost = "+${qemuvm} release \${QEMUVM_CONFIG}";
        RuntimeDirectory = "qemuvm-${name}";
        StateDirectory = "qemuvm/${name}";
        StateDirectoryMode = "0700";
        # Not system.slice: prepare pins that to the host's CPUs.
        Slice = "machine.slice";
        # SIGTERM to the launcher alone: it asks the guest to power down.
        KillMode = "mixed";
        TimeoutStopSec = vm.stopTimeout;
        # VFIO pins all guest RAM.
        LimitMEMLOCK = "infinity";
        Nice = -1;
      };
    };

  usbRules =
    vm:
    lib.concatMapStrings (d: ''
      SUBSYSTEM=="usb", ENV{DEVTYPE}=="usb_device", ATTR{idVendor}=="${d.vendor}", ATTR{idProduct}=="${d.product}", OWNER="${vm.user}"
    '') vm.usb;

  polkitRule = name: vm: ''
    polkit.addRule(function(action, subject) {
      if (action.id == "org.freedesktop.systemd1.manage-units" &&
          action.lookup("unit") == "qemuvm-${name}.service" &&
          subject.user == "${vm.user}") {
        return polkit.Result.YES;
      }
    });
  '';
in
{
  options.services.qemuvm = {
    package = lib.mkPackageOption pkgs "qemuvm" { };
    vms = mkOption {
      type = types.attrsOf (types.submodule vmModule);
      default = { };
      description = "VMs by name. Each is the unit qemuvm-<name>.service, started on demand.";
    };
  };

  config = lib.mkIf (cfg.vms != { }) {
    assertions = [
      {
        assertion = lib.length glassVms <= 1;
        message = "services.qemuvm: kvmfr makes one device here, and lookingGlass is on for ${lib.concatStringsSep ", " (map (each: each.name) glassVms)}.";
      }
    ];
    boot.extraModulePackages = lib.optional (glass != null) config.boot.kernelPackages.kvmfr;
    boot.kernelModules = lib.optional (glass != null) "kvmfr";
    boot.extraModprobeConfig = lib.optionalString (glass != null) ''
      options kvmfr static_size_mb=${toString glass.value.lookingGlass.sizeMiB}
    '';
    systemd.services = lib.mapAttrs' (
      name: vm: lib.nameValuePair "qemuvm-${name}" (unit name vm)
    ) cfg.vms;
    services.udev.extraRules =
      lib.concatMapStrings usbRules (lib.attrValues cfg.vms)
      # QEMU and looking-glass-client both run as `user`.
      + lib.optionalString (glass != null) ''
        SUBSYSTEM=="kvmfr", KERNEL=="kvmfr0", OWNER="${glass.value.user}", MODE="0600"
      '';
    security.polkit.extraConfig = lib.concatStrings (lib.mapAttrsToList polkitRule cfg.vms);
    # For benchmark variants. A variant may bind any PCI device, so this is
    # root for these users.
    environment.systemPackages = [ cfg.package ];
    security.sudo.extraRules = [
      {
        users = lib.unique (lib.mapAttrsToList (_: vm: vm.user) cfg.vms);
        commands = map (action: {
          # sudo matches the PATH-resolved path, not the store path it links to.
          command = "/run/current-system/sw/bin/qemuvm variant ${action} *";
          options = [ "NOPASSWD" ];
        }) [ "set" "clear" ];
      }
    ];
  };
}
