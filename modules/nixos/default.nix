# Every NixOS option module in this directory. Each one sets nothing until a
# host enables it, or sets only lazy config.lib scripts, so importing them all
# is free.
{
  imports = [
    ./ai-reboot.nix
    ./ai-rebuild.nix
    ./boot-guard.nix
    ./initrd-networkd-state.nix
    ./initrd-wifi.nix
    ./initrd-wireguard.nix
    ./backbone.nix
    ./btrfs.nix
    ./crypt-mount.nix
    ./frr-dryrun.nix
    ./gate.nix
    ./installscript.nix
    ./kexec.nix
    ./nix-gc-sudo.nix
    ./nvidia-compute.nix
    ./pyfan.nix
    ./pynixd.nix
    ./qemuvm.nix
    ./stash.nix
    ./playlist-archiver.nix
    ../secrets.nix
  ];
  disabledModules = [ "services/web-apps/stash.nix" ];
}
