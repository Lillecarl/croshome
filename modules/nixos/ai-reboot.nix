{
  config,
  lib,
  pkgs,
  ...
}:

let
  cfg = config.programs.ai-reboot;

  configFile = pkgs.writeText "ai-reboot.json" (
    builtins.toJSON {
      inherit (cfg) method tpm2Devices;
      kexec = {
        inherit (cfg.kexec) devices;
        inherit (config.boot.kexec.luks) keyFile;
      };
      tools = {
        cryptsetup = lib.getExe' pkgs.cryptsetup "cryptsetup";
        systemctl = lib.getExe' config.systemd.package "systemctl";
      };
    }
  );

  # polkit refuses a reboot from an SSH session, which logind counts as
  # inactive, so a remote caller needs this rule. The check before the reboot
  # is what makes it safe to hand out: a machine whose disk would wait at the
  # passphrase prompt is refused unless the caller says so.
  ai-reboot = pkgs.writers.writePython3Bin "ai-reboot" { flakeIgnore = [ "E501" ]; } (
    builtins.replaceStrings [ "@config@" ] [ "${configFile}" ] (builtins.readFile ./ai-reboot.py)
  );
in
{
  imports = [ ./kexec.nix ];

  options.programs.ai-reboot = {
    enable = lib.mkEnableOption "ai-reboot, a reboot that a remote caller may run without a password";
    method = lib.mkOption {
      type = lib.types.enum [
        "tpm"
        "kexec"
      ];
      default = "tpm";
      description = ''
        How the next boot unlocks its disks with nobody at the prompt.

        `tpm`: from the TPM. ai-reboot refuses while a device in
        `tpm2Devices` has no systemd-tpm2 token.

        `kexec`: `systemctl kexec`, with the key in
        `boot.kexec.luks.keyFile` carried to the next initrd in RAM (see
        ./kexec.nix). A cold boot asks for the passphrase as before.
        `ai-reboot enroll` makes the key and adds it to every device, which
        needs the passphrase once.
      '';
    };
    tpm2Devices = lib.mkOption {
      type = lib.types.listOf lib.types.str;
      default = [ ];
      example = [ "/dev/disk/by-id/md-name-any:root-part1" ];
      description = ''
        LUKS devices the next boot unlocks from the TPM. ai-reboot refuses to
        reboot while one of them has no systemd-tpm2 token.
      '';
    };
    kexec = {
      devices = lib.mkOption {
        type = lib.types.attrsOf lib.types.str;
        default = lib.mapAttrs (_: luks: luks.device) config.boot.initrd.luks.devices;
        defaultText = lib.literalExpression "lib.mapAttrs (_: luks: luks.device) config.boot.initrd.luks.devices";
        description = ''
          LUKS volumes the kexec key opens: the initrd's volume name to its
          device. Sets `boot.kexec.luks.volumes`.
        '';
      };
    };
    sudo = {
      users = lib.mkOption {
        type = lib.types.listOf lib.types.str;
        default = [ ];
        description = "Users that may run ai-reboot without a password.";
      };
      groups = lib.mkOption {
        type = lib.types.listOf lib.types.str;
        default = [ ];
        description = "Groups that may run ai-reboot without a password.";
      };
    };
  };

  config = lib.mkIf cfg.enable {
    assertions = lib.optionals (cfg.method == "kexec") [
      {
        assertion = cfg.kexec.devices != { };
        message = "programs.ai-reboot.method = \"kexec\" needs at least one device in programs.ai-reboot.kexec.devices.";
      }
      {
        assertion = config.boot.kexec.enable;
        message = "programs.ai-reboot.method = \"kexec\" needs boot.kexec.enable.";
      }
    ];

    boot.kexec.luks = lib.mkIf (cfg.method == "kexec") {
      keyFile = lib.mkDefault "/var/lib/ai-reboot/kexec.key";
      volumes = lib.mkDefault (lib.attrNames cfg.kexec.devices);
    };

    environment.systemPackages = [ ai-reboot ];

    # The stable path: sudo matches the command as the caller wrote it, and
    # ai-reboot re-executes itself by this path.
    security.sudo.extraRules = [
      {
        users = cfg.sudo.users;
        groups = cfg.sudo.groups;
        commands = [
          {
            command = "/run/current-system/sw/bin/ai-reboot";
            options = [ "NOPASSWD" ];
          }
        ];
      }
    ];
  };
}
