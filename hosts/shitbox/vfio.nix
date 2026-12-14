# The Windows gaming VM: qemuvm-win11.service (modules/nixos/qemuvm.nix).
#
# The card (09:00.0) is the host's compute card while the VM is off
# (hardware.nvidiaCompute). Each start stops nvidia-compute.target, refuses
# if anything still holds /dev/nvidia*, and moves the card to vfio-pci; each
# stop moves it back. docs/shitbox-gaming-vm.md has the rest.
#
# The guest hardware below copies what libvirt generated for the domain
# win11-4 (machine type, UUID, MAC, PCI addresses), so Windows sees the same
# machine. Its NVRAM and TPM state are seeded from libvirt's files.
{ pkgs, ... }:
let
  uuid = "c3d5b031-1166-46c0-b86e-ec9f09bb550b";
  device = attrs: [
    "-device"
    (builtins.toJSON attrs)
  ];
  rootPort = chassis: port: function: {
    driver = "pcie-root-port";
    inherit chassis port;
    id = "pci.${toString chassis}";
    bus = "pcie.0";
    addr = "0x1.0x${toString function}";
  };
in
{
  boot.initrd.kernelModules = [ "vfio-pci" ];
  boot.kernelModules = [
    "vfio"
    "vfio_pci"
    "vfio_iommu_type1"
  ];
  boot.kernelParams = [
    "amd_iommu=on"
    "iommu=pt"
    "kvm.ignore_msrs=1"
  ];
  hardware.nvidiaCompute.enable = true;

  # The RTX card's audio function (10de:228b) only. The card itself
  # (10de:2487) goes to nvidia until a VM start takes it.
  boot.extraModprobeConfig = ''
    options vfio-pci ids=10de:228b
    options kvm ignore_msrs=1 report_ignored_msrs=0
    softdep amdgpu pre: vfio_pci
    softdep i915 pre: vfio_pci
    softdep nvidia pre: vfio_pci
  '';

  # Until a driver initialises the card, it keeps scanning out the firmware's
  # boot frame on DP, and the monitor's auto input select jumps to it
  # whenever the Arc's output sleeps. A bus reset blanks it (measured
  # 2026-11-19, issue #10). It runs in the initrd before the LUKS prompt, so
  # the monitor has already left DP for the Arc when the prompt appears.
  #
  # The firmware makes the RTX the boot VGA device, so simpledrm wraps its boot
  # frame and fbcon takes it. With nothing claiming the RTX in the initrd, the
  # console stayed on that framebuffer after the reset, and the LUKS prompt
  # went to a dark output (boot of 2026-12-01). Unbinding it first, as
  # vfio-pci's claim of a boot VGA device did, lets fbcon take i915's.
  boot.initrd.systemd.services.rtx-blank = {
    description = "Reset the passthrough RTX so it stops showing the boot frame";
    wantedBy = [ "initrd.target" ];
    before = [ "cryptsetup-pre.target" ];
    unitConfig = {
      DefaultDependencies = false;
      ConditionPathExists = "/sys/bus/pci/devices/0000:09:00.0/reset";
    };
    serviceConfig = {
      Type = "oneshot";
      ExecStart = [
        # Only the framebuffer under the RTX: absent when the Arc boots first.
        # `$$`: systemd expands `$fb` itself, to nothing.
        "/bin/sh -c 'fb=/sys/bus/pci/devices/0000:09:00.0/simple-framebuffer.0; if [ -e $$fb/driver ]; then echo simple-framebuffer.0 > $$fb/driver/unbind; fi'"
        "/bin/sh -c 'echo 1 > /sys/bus/pci/devices/0000:09:00.0/reset'"
      ];
    };
  };

  services.qemuvm.vms.win11 = {
    user = "lillecarl";
    memoryMiB = 14336;
    # Windows Update holds a shutdown while it installs: an NVIDIA driver
    # install outlasted 180 s on 2026-12-06, and the kill interrupted it.
    stopTimeout = 600;
    environment.XDG_RUNTIME_DIR = "/run/user/1000";
    pci = [
      {
        address = "0000:09:00.0";
        hostDriver = "nvidia";
      }
      # Stays on vfio-pci: boot.extraModprobeConfig claims it.
      { address = "0000:09:00.1"; }
    ];
    devices = [ "/dev/pool/winthin" ];
    usb = import ./vm-usb.nix;
    stopUnits = [ "nvidia-compute.target" ];
    holders = [ "/dev/nvidia" ];
    # 5 cores and their SMT siblings to the guest; QEMU's other threads on
    # core 6 (CPUs 5, 11). Linux keeps every CPU: confining its slices to
    # core 6 made the desktop unusable while the VM ran (2026-12-07).
    vcpuPins = [
      0
      6
      1
      7
      2
      8
      3
      9
      4
      10
    ];
    emulatorCpus = [
      5
      11
    ];
    firmware.varsSeed = "/var/lib/libvirt/qemu/nvram/win11-4_VARS.fd";
    tpm = {
      enable = true;
      seed = "/var/lib/libvirt/swtpm/${uuid}/tpm2/tpm2-00.permall";
    };
    # The host is on Wi-Fi, which cannot be bridged.
    network.enable = true;
    # The host has a global IPv6 address (WireGuard) but no IPv6 default
    # route. passt still gave the guest IPv6, and Windows Update's downloads
    # over it failed with 0x8024601D (2026-12-06).
    network.passtArgs = [ "--ipv4-only" ];
    shares.lillecarl = "/home/lillecarl";
    # The guest's frames for looking-glass-client, when wanted. The Windows
    # side needs the IVSHMEM driver and the Looking Glass host app, B7 like
    # the client.
    lookingGlass = {
      enable = true;
      bus = "pci.7";
    };
    # vmagent: `vmagent unlock` types the PIN at the lock screen.
    qmpClients = [
      "remapper"
      "vmagent"
    ];
    # qga: qemu-guest-agent from virtio-win's guest tools. agent and
    # agent-user: pkgs/vmagent as SYSTEM and as the logged-in user; qga
    # installs them.
    serialPorts = {
      qga = "org.qemu.guest_agent.0";
      agent = "org.lillecarl.agent";
      agent-user = "org.lillecarl.agent.user";
      # The GPU's state for domicile (home/vmagent.nix).
      metrics = "org.lillecarl.metrics";
    };
    args = [
      "-machine"
      "pc-q35-9.0,usb=off,vmport=off,i8042=off,dump-guest-core=off,hpet=off,acpi=on"
      "-cpu"
      "host,migratable=off,topoext=on,svm=on,hv-time=on,hv-passthrough=on,kvm-hint-dedicated=on,kvm-poll-control=on"
      "-smp"
      "10,sockets=1,dies=1,clusters=1,cores=5,threads=2"
      "-uuid"
      uuid
      "-rtc"
      "base=localtime,driftfix=slew"
      "-global"
      "kvm-pit.lost_tick_policy=delay"
      "-global"
      "ICH9-LPC.disable_s3=1"
      "-global"
      "ICH9-LPC.disable_s4=1"
      "-global"
      "ICH9-LPC.noreboot=off"
      "-watchdog-action"
      "reset"
      "-boot"
      "menu=on,strict=on"
      "-blockdev"
      (builtins.toJSON {
        driver = "host_device";
        filename = "/dev/pool/winthin";
        aio = "native";
        node-name = "disk0";
        discard = "unmap";
        cache = {
          direct = true;
          no-flush = false;
        };
      })
      # virtio-win: drivers, guest tools and qemu-ga for Windows.
      "-blockdev"
      (builtins.toJSON {
        driver = "file";
        filename = "${pkgs.virtio-win.src}";
        node-name = "cd0-file";
        read-only = true;
      })
      "-blockdev"
      (builtins.toJSON {
        driver = "raw";
        node-name = "cd0";
        file = "cd0-file";
        read-only = true;
      })
      "-audiodev"
      (builtins.toJSON {
        id = "audio1";
        driver = "pipewire";
        "in" = {
          mixing-engine = false;
          stream-name = "vminput";
        };
        out = {
          mixing-engine = false;
          stream-name = "vmoutput";
        };
      })
    ]
    ++ device (rootPort 1 16 0 // { multifunction = true; })
    ++ device (rootPort 2 17 1)
    ++ device (rootPort 3 18 2)
    ++ device (rootPort 4 19 3)
    ++ device (rootPort 5 20 4)
    ++ device (rootPort 6 21 5)
    # Looking Glass's IVSHMEM device (lookingGlass below). Never a
    # virtio-balloon: VFIO pins all guest RAM, so a balloon cannot reclaim
    # any, and Looking Glass's docs report VFIO slowdowns from it.
    ++ device (rootPort 7 14 6)
    ++ device (rootPort 8 15 7)
    ++ device {
      driver = "virtio-serial-pci";
      id = "vserial0";
      bus = "pci.8";
      addr = "0x0";
    }
    ++ device {
      driver = "vfio-pci";
      host = "0000:09:00.0";
      id = "hostdev0";
      bus = "pci.1";
      addr = "0x0";
      rombar = 1;
    }
    ++ device {
      driver = "vfio-pci";
      host = "0000:09:00.1";
      id = "hostdev1";
      bus = "pci.2";
      addr = "0x0";
    }
    ++ device {
      driver = "vhost-user-fs-pci";
      id = "fs0";
      chardev = "fs-lillecarl";
      tag = "/lillecarl";
      bus = "pci.3";
      addr = "0x0";
    }
    ++ device {
      driver = "virtio-net-pci";
      netdev = "net0";
      id = "nic0";
      mac = "02:00:00:12:34:57";
      bus = "pci.4";
      addr = "0x0";
    }
    ++ device {
      driver = "qemu-xhci";
      p2 = 15;
      p3 = 15;
      id = "usb";
      bus = "pci.5";
      addr = "0x0";
    }
    # What the remapper's forwarded keyboard types into. Booted with the VM,
    # so it is the only keyboard QEMU hands evdev input to.
    ++ device {
      driver = "usb-kbd";
      id = "kbd0";
      bus = "usb.0";
    }
    ++ device {
      driver = "virtio-blk-pci";
      bus = "pci.6";
      addr = "0x0";
      drive = "disk0";
      id = "virtio-disk0";
      bootindex = 1;
      write-cache = "on";
    }
    ++ device {
      driver = "ide-cd";
      bus = "ide.1";
      id = "sata0-0-1";
      drive = "cd0";
    }
    ++ device {
      driver = "tpm-crb";
      tpmdev = "tpm0";
      id = "tpm0";
    }
    ++ device {
      driver = "ich9-intel-hda";
      id = "sound0";
      bus = "pcie.0";
      addr = "0x1b";
    }
    ++ device {
      driver = "hda-micro";
      id = "sound0-codec0";
      bus = "sound0.0";
      cad = 0;
      audiodev = "audio1";
    };
  };

  environment.systemPackages = [
    pkgs.looking-glass-client
    # The guest agent's CLI; `vmagent install` puts the agent in Windows.
    pkgs.vmagent
  ];

  # libinput ignores the device remapper feeds the VM (home/remapper.nix).
  services.udev.packages = [ pkgs.remapper.plugins.qemuvm ];
}
