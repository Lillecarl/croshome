# The Windows gaming VM: libvirt, and a hook that frees the NVIDIA card,
# reserves hugepages and pins the host to one core while the VM runs.
#
# The card (09:00.0) is the host's compute card while the VM is off
# (hardware.nvidiaCompute). Both hostdevs in the domain are managed='yes', so
# libvirt moves 09:00.0 from nvidia to vfio-pci at start and back after stop.
# That unbind blocks while anything holds /dev/nvidia*, so `prepare` stops
# nvidia-compute.target and refuses to start the VM if a holder is left.
# docs/shitbox-gaming-vm.md has the rest.
#
# The domain itself (win11-4) is libvirt state under /var/lib/libvirt, defined
# once by NixVirt from ~/Code/nixos and kept there; this config does not
# redefine it. resources/gamingvm.xml.nix in that repository is the source if
# it ever needs defining again.
{
  config,
  lib,
  pkgs,
  ...
}:
let
  vm = "win11-4";
  memoryMiB = 14336;
  # 2M pages for the VM, plus 64 (128MiB) for overhead.
  hugepages = memoryMiB / 2 + 64;
  compactionDefault = 20;

  systemctl = "${config.systemd.package}/bin/systemctl";
  virsh = "${pkgs.libvirt}/bin/virsh";
  sysctl = lib.getExe pkgs.sysctl;
  fuser = lib.getExe' pkgs.psmisc "fuser";
  slices = [
    "init.scope"
    "system.slice"
    "user.slice"
  ];
  pin =
    cpus:
    lib.concatMapStringsSep "\n" (
      s: "${systemctl} set-property --runtime -- ${s} AllowedCPUs=${cpus}"
    ) slices;

  hook = pkgs.writeShellScript "${vm}-hook" ''
    # https://libvirt.org/hooks.html#etc-libvirt-hooks-qemu
    vmname=$1 event=$2
    [ "$vmname" = ${vm} ] || exit 0

    case $event in
      prepare)
        ${systemctl} stop nvidia-compute.target
        # No /dev/nvidia* at all (driver not loaded) also lands here: free.
        if ${fuser} -s /dev/nvidia* 2>/dev/null; then
          echo "${vm}: the NVIDIA card is still in use:" >&2
          ${fuser} -v /dev/nvidia* >&2
          exit 1
        fi
        ${sysctl} -w vm.compaction_proactiveness=1
        echo 3 > /proc/sys/vm/drop_caches
        echo 1 > /proc/sys/vm/compact_memory
        ${virsh} allocpages 2M ${toString hugepages} || {
          echo "failed to allocate hugepages for ${vm}" >&2
          exit 1
        }
        ;;
      started)
        pgid=$(ps -o pgid= "$(cat /var/run/libvirt/qemu/${vm}.pid)" | tr -d ' ')
        ${pkgs.util-linux}/bin/renice -1 -g "$pgid"
        # Linux keeps the 6th physical core; the VM gets the rest.
        ${pin "5,11"}
        ;;
      release)
        ${virsh} allocpages 2M 0
        ${pin "0-11"}
        ${sysctl} -w vm.compaction_proactiveness=${toString compactionDefault}
        # libvirt has rebound the card to nvidia before `release`.
        ${systemctl} start --no-block nvidia-compute.target
        ;;
    esac
  '';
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
    "vfio_iommu_type1.allow_unsafe_interrupts=1"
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

  virtualisation.libvirtd = {
    enable = true;
    qemu = {
      swtpm.enable = true;
      vhostUserPackages = [ pkgs.virtiofsd ];
    };
    hooks.qemu.${vm} = hook;
  };
  programs.virt-manager.enable = true;
  users.users.lillecarl.extraGroups = [ "libvirtd" ];

  environment.systemPackages = [ pkgs.looking-glass-client ];

  # libinput ignores the device remapper feeds the VM (home/remapper.nix).
  services.udev.packages = [ pkgs.remapper.plugins.libvirt ];
}
