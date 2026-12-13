/*
  nixpkgs' nixos/modules/system/boot/kexec.nix, plus `boot.kexec.luks`:
  a kexec that carries a LUKS key to the next initrd in RAM. Written to go
  upstream as a change to that file, which it replaces here.
*/
{
  config,
  pkgs,
  lib,
  ...
}:

let
  cfg = config.boot.kexec;

  explicitKeyFiles = lib.filter (
    volume: (config.boot.initrd.luks.devices.${volume}.keyFile or null) != null
  ) cfg.luks.volumes;
in
{
  disabledModules = [ "system/boot/kexec.nix" ];

  meta = {
    inherit (pkgs.kexec-tools.meta) maintainers;
  };

  options.boot.kexec = {
    enable = lib.mkEnableOption "kexec" // {
      default = lib.meta.availableOn pkgs.stdenv.hostPlatform pkgs.kexec-tools;
      defaultText = lib.literalExpression "lib.meta.availableOn pkgs.stdenv.hostPlatform pkgs.kexec-tools";
    };

    luks = {
      keyFile = lib.mkOption {
        type = lib.types.nullOr lib.types.str;
        default = null;
        example = "/var/lib/kexec-luks/key";
        description = ''
          A key that opens every volume in {option}`boot.kexec.luks.volumes`.
          When set, `systemctl kexec` puts it in the next initrd as
          {file}`/etc/cryptsetup-keys.d/<volume>.key`, where
          systemd-cryptsetup finds it, so the kexec boots with no passphrase.
          The initrd in the boot loader stays as it is: a cold boot asks for
          the passphrase as before, and so does a kexec while this file is
          missing or does not open a volume.

          The key opens the disks, so keep it on an encrypted filesystem,
          readable by root alone. Add it to each device once:
          `cryptsetup luksAddKey <device> <keyFile>`.
        '';
      };

      volumes = lib.mkOption {
        type = lib.types.listOf lib.types.str;
        default = lib.attrNames config.boot.initrd.luks.devices;
        defaultText = lib.literalExpression "lib.attrNames config.boot.initrd.luks.devices";
        description = "Names of the LUKS volumes, as {option}`boot.initrd.luks.devices` has them, that the key opens.";
      };
    };
  };

  config = lib.mkIf cfg.enable {
    assertions = lib.optionals (cfg.luks.keyFile != null) [
      {
        # systemd-cryptsetup looks in /etc/cryptsetup-keys.d only when
        # crypttab names no key file.
        assertion = explicitKeyFiles == [ ];
        message = "boot.kexec.luks: these LUKS volumes set keyFile, so the kexec key is never tried: ${toString explicitKeyFiles}";
      }
    ];

    environment.systemPackages = [ pkgs.kexec-tools ];

    systemd.services.prepare-kexec = {
      description = "Preparation for kexec";
      wantedBy = [ "kexec.target" ];
      before = [ "systemd-kexec.service" ];
      # No RequiresMountsFor: the kexec transaction stops those mounts, so
      # systemd drops this start job as a conflict, silently. Ordering cannot
      # help either, as a stop always runs before a start. This runs as the
      # transaction begins, before any mount stops.
      unitConfig.DefaultDependencies = false;
      serviceConfig.Type = "oneshot";
      path = [
        pkgs.kexec-tools
      ]
      ++ lib.optionals (cfg.luks.keyFile != null) [
        pkgs.coreutils
        pkgs.cpio
        pkgs.findutils
      ];
      script = ''
        p=$(readlink -f /nix/var/nix/profiles/system)
        if ! [[ -d $p ]]; then
          echo "Could not find system profile for prepare-kexec"
          exit 1
        fi
      ''
      + lib.optionalString (cfg.luks.keyFile != null) ''
        # Replace any kernel loaded already: `systemctl kexec` loads the boot
        # loader's default entry before this runs, and that has no key.
        if [[ -f ${lib.escapeShellArg cfg.luks.keyFile} ]]; then
          work=$(mktemp -d /run/prepare-kexec.XXXXXX)
          trap 'rm -rf "$work"' EXIT
          cp "$p/initrd" "$work/initrd"
          chmod u+w "$work/initrd"
          if [[ -x $p/append-initrd-secrets ]]; then
            # Shutdown may be unmounting /tmp by now.
            TMPDIR=$work "$p/append-initrd-secrets" "$work/initrd"
          fi
          keys=$work/root/etc/cryptsetup-keys.d
          mkdir -p "$keys"
          chmod 0700 "$keys"
          for volume in ${lib.escapeShellArgs cfg.luks.volumes}; do
            install -m 0400 ${lib.escapeShellArg cfg.luks.keyFile} "$keys/$volume.key"
          done
          # The kernel reads an uncompressed archive only at a 4-byte offset,
          # and skips zeros before it.
          truncate --size %4 "$work/initrd"
          (cd "$work/root" && find etc/cryptsetup-keys.d -print0 | sort -z \
            | cpio --quiet -o -H newc -R +0:+0 --reproducible --null) >> "$work/initrd"
          echo "Loading NixOS system via kexec, with a key for: ${toString cfg.luks.volumes}"
          kexec --load "$p/kernel" --initrd="$work/initrd" --append="$(cat "$p/kernel-params") init=$p/init"
          exit 0
        fi
        echo "${cfg.luks.keyFile} is missing; the kexec asks for the LUKS passphrase"
      ''
      + ''
        # Don't load the current system profile if we already have a kernel loaded
        if [[ 1 = "$(</sys/kernel/kexec_loaded)" ]] ; then
          echo "kexec kernel has already been loaded, prepare-kexec skipped"
          exit 0
        fi

        echo "Loading NixOS system via kexec."
        exec kexec --load "$p/kernel" --initrd="$p/initrd" --append="$(cat "$p/kernel-params") init=$p/init"
      '';
    };
  };
}
