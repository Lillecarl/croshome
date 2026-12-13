/*
  ai-reboot's kexec method on a QEMU guest with a LUKS disk.

  The first boot cannot name the LUKS device: the disk is blank then.
  `locked` is the booted system plus that device in its initrd, with no
  key file, so a cold boot of it waits for the passphrase.
*/
{ mkTest }:
mkTest (
  { systems, ... }:
  {
    name = "ai-reboot-kexec";
    backend = "qemu";
    phases.test = {
      script = ../ai-reboot-kexec.py;
      after = [ "boot" ];
    };
    nodes.one =
      { pkgs, settings, ... }:
      {
        imports = [ ../../modules/nixos/ai-reboot.nix ];
        vivarium.lateClosure = [ settings.locked ];
        vivarium.efi = true;
        # kexec was OOM-killed at the default 512M: it loads the 30M initrd
        # while a copy of it sits in /run.
        vivarium.memory = "1024M";
        vivarium.disks = [
          {
            name = "secret";
            size = 64;
          }
        ];
        environment.systemPackages = [ pkgs.cryptsetup ];

        users.users.alice = {
          isNormalUser = true;
          uid = 1000;
        };
        programs.ai-reboot = {
          enable = true;
          method = "kexec";
          sudo.users = [ "alice" ];
          kexec.devices.secret = "/dev/disk/by-id/virtio-secret";
        };
      };
    settings.locked = "${(systems.one.extendModules {
      modules = [
        {
          boot.initrd.luks.devices.secret.device = "/dev/disk/by-id/virtio-secret";
        }
      ];
    }).config.system.build.toplevel
    }";
  }
)
