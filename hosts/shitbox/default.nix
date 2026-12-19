# shitbox: the desktop. Ryzen, Intel Arc for domicile, an NVIDIA card for the
# Windows VM. Moved here from ~/Code/nixos.
#
# Two things must not break: the disk (./hardware.nix) and the graphical
# session (./desktop.nix, ./domicile.nix, ./home). ./check-contract diffs both
# against a reference before anything is activated.
{ lib, pkgs, ... }:
{
  imports = [
    ../../profiles/nixos/base.nix
    ./hardware.nix
    ./desktop.nix
    ./vfio.nix
    ./fans.nix
    ./wireguard.nix
    ./backbone.nix
    ./initrd-remote.nix
    ./secureboot.nix
    ./audio.nix
    ./build-caches.nix
    ./domicile.nix
    ./priority.nix
    ./metrics.nix
    ./dynhetz.nix
    ./pynixd.nix
    ./cuda.nix
  ];

  config = {
    networking = {
      hostName = "shitbox";
      hostId = "43211234";
      networkmanager.enable = true;
      firewall.enable = true;
    };

    users.users.lillecarl = {
      uid = 1000;
      extraGroups = [
        "wheel"
        "networkmanager"
        "video"
        "input"
        "uinput"
        "i2c"
      ];
    };
    home-manager.users.lillecarl = import ./home.nix;

    # adb and fastboot for the Fairphone (hosts/fp4). systemd grants USB access.
    environment.systemPackages = [ pkgs.android-tools ];

    # A desktop, not a model server.
    services.ollama.enable = lib.mkForce false;

    programs.ai-rebuild = {
      enable = true;
      sudo.users = [ "lillecarl" ];
    };
    # 2026-12-19 the root had every chunk allocated and its metadata full, so
    # writes failed with 10G of data free. The guard balances before that.
    services.btrfs-housekeeping = {
      enable = true;
      headroomGuard.enable = true;
      sudoUsers = [ "lillecarl" ];
    };

    # Installed as 20.09; stateful defaults (home-manager included) follow it.
    system.stateVersion = "20.09";
  };
}
