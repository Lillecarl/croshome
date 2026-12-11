# An NVIDIA card for CUDA and NVML only: no display, no DRM node, no
# graphics driver. Written for a card that libvirt also hands to a VM, so
# nothing on the desktop may hold it open by accident.
#
# Not hardware.nvidia: its desktop path puts NVIDIA's EGL, GBM and Vulkan
# drivers into /run/opengl-driver, and then any program that probes for GPUs
# opens /dev/nvidia*. An open handle blocks the driver unbind that a VM start
# needs. Its datacenter path adds fabricmanager, which only NVSwitch systems
# use.
{
  config,
  lib,
  pkgs,
  ...
}:

let
  cfg = config.hardware.nvidiaCompute;
  false' = lib.getExe' pkgs.coreutils "false";
  nvidia-modprobe = lib.getExe' pkgs.nvidia-modprobe "nvidia-modprobe";

  # The compute libraries alone, so the graphics loaders find nothing of
  # NVIDIA's under /run/opengl-driver. CUDA programs in nixpkgs look for
  # libcuda there (addDriverRunpath).
  computeLibs = pkgs.runCommand "nvidia-compute-libs-${cfg.package.version}" { } ''
    mkdir -p $out/lib
    for pattern in ${lib.escapeShellArgs cfg.libraries}; do
      found=
      for f in ${cfg.package.out}/lib/$pattern; do
        [ -e "$f" ] || continue
        ln -s "$f" $out/lib/
        found=1
      done
      [ -n "$found" ] || { echo "no library matches $pattern" >&2; exit 1; }
    done
  '';
in
{
  options.hardware.nvidiaCompute = {
    enable = lib.mkEnableOption "an NVIDIA card for CUDA and NVML only, with no display";

    package = lib.mkOption {
      type = lib.types.package;
      default = config.boot.kernelPackages.nvidiaPackages.stable;
      defaultText = lib.literalExpression "config.boot.kernelPackages.nvidiaPackages.stable";
      description = "The NVIDIA driver. Its open kernel module is used.";
    };

    libraries = lib.mkOption {
      type = lib.types.listOf lib.types.str;
      # libcuda dlopens gpucomp, nvvm, nvvm70, ptxjitcompiler and tileiras
      # (strings in 595.112.07); none of them is linked, so ldd shows nothing.
      default = [
        "libcuda.so*"
        "libcudadebugger.so*"
        "libnvidia-gpucomp.so*"
        "libnvidia-ml.so*"
        "libnvidia-nvvm*.so*"
        "libnvidia-ptxjitcompiler.so*"
        "libnvidia-tileiras.so*"
      ];
      description = ''
        Globs over the driver's lib directory to link into
        /run/opengl-driver/lib. Each must match at least one file. Never a
        graphics library or ICD: see the comment at the top of this module.
      '';
    };
  };

  config = lib.mkIf cfg.enable {
    boot = {
      extraModulePackages = [ cfg.package.open ];
      # nvidia_uvm eagerly: with the open module the softdep alone does not
      # load it (nixpkgs#334180), and CUDA needs it.
      kernelModules = [
        "nvidia"
        "nvidia_uvm"
      ];
      blacklistedKernelModules = [
        "nouveau"
        "nova_core"
        "nvidiafb"
        "nvidia_drm"
        "nvidia_modeset"
      ];
      # A blacklist only stops alias loading. `install … false` makes an
      # explicit modprobe of the display modules fail too.
      extraModprobeConfig = ''
        softdep nvidia post: nvidia-uvm
        install nvidia_drm ${false'}
        install nvidia_modeset ${false'}
      '';
    };

    # The open module runs the GPU through its GSP firmware.
    hardware.firmware = [ cfg.package.firmware ];

    hardware.graphics = {
      enable = true;
      extraPackages = [ computeLibs ];
    };

    services.udev.extraRules = ''
      ACTION=="add", SUBSYSTEM=="module", KERNEL=="nvidia|nvidia_uvm", RUN+="${lib.getExe' pkgs.coreutils "mkdir"} -m 755 -p /dev/char"
      ACTION=="add", SUBSYSTEM=="module", KERNEL=="nvidia", RUN+="${nvidia-modprobe} -c 255"
      ACTION=="add", SUBSYSTEM=="module", KERNEL=="nvidia", RUN+="${pkgs.runtimeShell} -c 'for i in $$(cat /proc/driver/nvidia/gpus/*/information | grep Minor | cut -d \  -f 4); do ${nvidia-modprobe} -c $${i} || exit; done'"
      ACTION=="add", SUBSYSTEM=="module", KERNEL=="nvidia_uvm", RUN+="${nvidia-modprobe} -u -c 0"
      # Without persistence the driver tears the GPU down between clients, and
      # every client wakes it to P0: 40-42 W on the RTX 3060, against 7 W in
      # P8 with it on (measured 2026-11-30). The legacy mode is a driver flag,
      # not an open file, so it does not block an unbind; a rebind resets it.
      ACTION=="bind", SUBSYSTEM=="pci", DRIVER=="nvidia", RUN+="${lib.getExe' cfg.package.bin "nvidia-smi"} -i %k -pm 1"
    '';

    environment.systemPackages = [ cfg.package.bin ];

    # Every service that uses the card is PartOf and WantedBy this target, so
    # stopping it frees the card (see hosts/shitbox/vfio.nix).
    systemd.targets.nvidia-compute = {
      description = "Services that use the NVIDIA compute card";
      wantedBy = [ "multi-user.target" ];
    };
  };
}
