# shitbox's disk, boot and hardware: AMD Ryzen, Intel Arc for the host, an
# NVIDIA card for compute that the gaming VM borrows (./vfio.nix).
#
# The disk was laid out by disko from ~/Code/nixos; this states what that
# produced, as plain values, because disko is only needed to format:
#
#   USB stick  ESP, partlabel USBEFI2, mounted on /boot
#   2x SSD     mdraid1 "root" -> LUKS "crypted" -> LVM vg "pool"
#              pool/nixos  btrfs, subvolumes rootfs /home /nix /var
#              pool/swap   swap
#              pool/srv    btrfs, /srv: a thin LV in pool/thin_pool
#              pool/bigthin  thin pool, the Windows VM's disk
#
# The initrd unlocks LUKS, at the console or over SSH on :2222. ./contract.nix pins every value that matters
# here, checked with ./check-contract before activating a change.
{
  config,
  lib,
  pkgs,
  utils,
  ...
}:
let
  pool ="/dev/pool/nixos";
  # noatime: on btrfs an atime update is a copy-on-write of the metadata tree.
  subvol = name: extra: {
    device = pool;
    fsType = "btrfs";
    options = [
      "subvol=${name}"
      "noatime"
    ]
    ++ extra;
  };

  # The LVs the initrd activates. Every other LV in the pool waits for
  # lvm-activate-rest in stage 2.
  initrdLVs = [
    "nixos"
    "swap"
  ];
  # Both spellings of an LV's path. A by-uuid or by-label device escapes this,
  # so name LVs by path.
  lvOf =
    device:
    lib.findFirst (n: n != null) null (
      map (p: if lib.hasPrefix p device then lib.removePrefix p device else null) [
        "/dev/pool/"
        "/dev/mapper/pool-"
      ]
    );
  lateMounts = lib.filter (
    fs:
    let
      lv = if fs.device == null then null else lvOf fs.device;
    in
    lv != null && !lib.elem lv initrdLVs
  ) (lib.attrValues config.fileSystems);
  lateMountUnits = map (fs: "${utils.escapeSystemdPath fs.mountPoint}.mount") lateMounts;
in
{
  # Such a mount without nofail fails into emergency mode whenever its LV does
  # not come up, and root has no password there: ../../docs/shitbox-boot.md.
  assertions = map (fs: {
    assertion = lib.elem "nofail" fs.options;
    message = "shitbox: ${fs.mountPoint} is on ${fs.device}, which the initrd does not activate. Add \"nofail\" to its options, or the LV to initrdLVs in hosts/shitbox/hardware.nix. See docs/shitbox-boot.md.";
  }) lateMounts;

  fileSystems = {
    "/" = subvol "rootfs" [ "defaults" ];
    "/home" = subvol "/home" [ "compress=zstd" ];
    "/nix" = subvol "/nix" [ "compress=zstd" ];
    "/var" = subvol "/var" [ "defaults" ];
    # Build caches (domicile's engine tree, cargo's build directories) on a
    # volume of their own, so they cannot fill the pool / and /nix share.
    "/srv" = {
      device = "/dev/pool/srv";
      fsType = "btrfs";
      options = [
        "noatime"
        # Caches must not stop a boot. nofail drops the ordering before
        # local-fs.target, so tmpfiles needs its own: it creates /srv/cargo,
        # which belongs on this volume and not under the mount point.
        "nofail"
        "x-systemd.device-timeout=60s"
        "x-systemd.before=systemd-tmpfiles-setup.service"
      ];
    };
    "/boot" = {
      device = "/dev/disk/by-partlabel/USBEFI2";
      fsType = "vfat";
      options = [
        "umask=0077"
        "flush"
        "noatime"
        "errors=remount-ro"
        # A dead stick must not stop a boot that got past it. An unmounted
        # /boot still fails a switch: the initrd's SSH keys are missing.
        "nofail"
        "x-systemd.device-timeout=15s"
      ];
    };
  };

  swapDevices = [
    {
      device = "/dev/pool/swap";
      priority = 25;
      discardPolicy = "both";
    }
  ];

  boot.swraid.enable = true;
  # mdmonitor wants MAILADDR or PROGRAM and has neither; it only nags.
  systemd.services.mdmonitor.enable = false;

  boot.initrd.luks.devices.crypted = {
    device = "/dev/disk/by-id/md-name-any:root-part1";
    allowDiscards = true;
    # AES runs on VAES here, so dm-crypt's work queues cost more latency than
    # the cipher. Baseline before this: 122 us mean QD1 4k read, 840 us fsync.
    bypassWorkqueues = true;
    # The TPM unlocks it when PCR 7 matches: Secure Boot on, our keys
    # (./secureboot.nix). The passphrase slot stays for the console and SSH.
    # Enrolled by hand:
    #   systemd-cryptenroll --tpm2-device=auto --tpm2-pcrs=7 <device>
    # tries=0 is unlimited. The default of 3 counts the TPM's refusal, and
    # after the last one no prompt is left: the boot waits for the root device
    # until DefaultDeviceTimeoutSec below.
    crypttabExtraOpts = [
      "tpm2-device=auto"
      "tries=0"
    ];
  };
  services.lvm.boot.thin.enable = true;

  # The initrd activates only what boot needs. Left to activate the whole VG,
  # its udev-started vgchange is still running thin_check on the VM pools when
  # the initrd tears down for switch-root. The kill reads as "Check of pool
  # ... failed. Manual repair required!" and leaves the pools inactive with
  # their _tmeta half up, and stage 2 skips the VG as already handled
  # (/run/lvm/vgs_online). Measured 2026-11-19 (issue #12); both pools then
  # passed thin_check when activated by hand.
  boot.initrd.systemd.contents."/etc/lvm/lvm.conf".text = ''
    activation/auto_activation_volume_list = [ ${lib.concatMapStringsSep ", " (lv: ''"pool/${lv}"'') initrdLVs} ]
  '';
  systemd.services.lvm-activate-rest = {
    description = "Activate the LVs the initrd leaves alone (/srv, VM thin pools)";
    # Before the mounts on them: after local-fs.target, a mount and this unit
    # wait for each other until the mount times out. Hence no default
    # dependencies, which order a service after sysinit.target.
    unitConfig.DefaultDependencies = false;
    wantedBy = lateMountUnits ++ [ "multi-user.target" ];
    before = lateMountUnits ++ [
      "qemuvm-win11.service"
      "shutdown.target"
    ];
    conflicts = [ "shutdown.target" ];
    after = [ "systemd-udevd.service" ];
    serviceConfig = {
      Type = "oneshot";
      RemainAfterExit = true;
      ExecStart = "${lib.getExe' config.services.lvm.package "lvm"} vgchange -aay pool";
    };
  };

  # The boot loader is lanzaboote: ./secureboot.nix.
  boot.loader.efi = {
    canTouchEfiVariables = true;
    efiSysMountPoint = "/boot";
  };

  boot.initrd = {
    availableKernelModules = [
      "ahci"
      "xhci_pci"
      "nvme"
      "sd_mod"
      "usbhid"
      "igc" # initrd SSH unlock over the onboard NIC
    ];
    kernelModules = [ "i915" ]; # vfio-pci: ./vfio.nix
    # systemd stage 1 (the only kind since nixpkgs 26.05). Remote unlock:
    # ssh -p 2222 root@<ip> lands in the password agent and asks for the
    # LUKS passphrase; boot continues once it is accepted.
    systemd = {
      users.root.shell = "/bin/systemd-tty-ask-password-agent";
      # The wait for the root device includes a person typing the passphrase,
      # whenever the TPM does not unlock. The 90 s default ends in emergency
      # mode. Finite, because it covers every initrd device: see
      # ../dynhetz/initrd-ssh.nix.
      settings.Manager.DefaultDeviceTimeoutSec = "45min";
      network = {
        enable = true;
        networks."10-boot" = {
          matchConfig.Driver = "igc";
          networkConfig.DHCP = "ipv4";
          dhcpV4Config.Hostname = "shitbox-boot";
        };
      };
    };
    dropNetworkdState.enable = true;
    network = {
      enable = true;
      # Stage 2 is NetworkManager; hand it a clean interface.
      flushBeforeStage2 = true;
      ssh = {
        enable = true;
        port = 2222;
        authorizedKeys = [
          "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIAHZ3pA0vIXiKQuwfM1ks8TipeOxfDT9fgo4xMi9iiWr lillecarl@lillecarl.com"
          "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIF4AwtWUz3usygb2J6owsUJs4X2yTchIGZyI+VDE76tF"
        ];
        # On the ESP, so they exist before anything is unlocked.
        hostKeys = [
          "/boot/ssh/ed25519"
          "/boot/ssh/rsa"
        ];
      };
    };
  };

  boot.kernelModules = [
    "kvm-amd"
    "i915"
    "nct6775" # ROG STRIX B550-F GAMING WIFI II sensors
    "drivetemp" # SATA drives' temperatures
  ];
  # enable_guc=2: the GuC loads HuC only; i915's own RPS runs the Arc. The DG2
  # default, GuC submission and SLPC, idled it higher, ASPM L1 on, 2026-12-01:
  # 17.2-17.7 W here against 19.0-19.4 W with SLPC, whose ignore_eff_freq and
  # power_saving profile changed nothing.
  boot.kernelParams = [
    "i915.enable_guc=2"
    "acpi_enforce_resources=lax"
    "mitigations=off"
    "nohibernate"
  ];
  # nouveau, nvidia_drm and nvidia_modeset: hardware.nvidiaCompute.
  boot.blacklistedKernelModules = [ "radeon" ];

  hardware.cpu.amd.updateMicrocode = true;
  # mt7921e WiFi and Bluetooth need it.
  hardware.enableRedistributableFirmware = true;
  hardware.i2c.enable = true; # ddcutil
  hardware.graphics = {
    enable = true;
    extraPackages = with pkgs; [
      intel-media-driver # Arc
      intel-vaapi-driver
    ];
  };
  # amd-pstate-epp in active mode: powersave still boosts under load, with the
  # firmware's balance_performance EPP. performance pinned EPP to performance:
  # measured 23.6 W against 22.4 W package power, same load, 2026-12-01.
  powerManagement.cpuFreqGovernor = "powersave";
  # Sets the EPP: balanced is balance_performance, power-saver is power. A
  # second writer of energy_performance_preference would undo the user's pick.
  services.power-profiles-daemon.enable = true;

  services.udev.extraRules = ''
    ACTION=="add|change", SUBSYSTEM=="block", ATTR{queue/scheduler}=="*kyber*", ATTR{queue/scheduler}="kyber"
    # Keep the SINOWEALTH mouse from waking the machine. On an interface's
    # bind, because usbhid turns wakeup on as it probes the mouse's keyboard
    # interface, after the device's own add event.
    ACTION=="bind", SUBSYSTEM=="usb", ENV{DEVTYPE}=="usb_interface", ATTRS{idVendor}=="258a", ATTRS{idProduct}=="0033", RUN+="${pkgs.runtimeShell} -c 'echo disabled > /sys$devpath/../power/wakeup'"
  '';

  nixpkgs.hostPlatform = lib.mkDefault "x86_64-linux";
}
