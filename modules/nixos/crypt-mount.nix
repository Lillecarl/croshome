# A remote directory over SFTP, mounted through rclone crypt: file contents
# and names are encrypted before they leave the host. Made for Hetzner
# storage boxes, which speak SFTP with keys on port 23. A subaccount per mount
# keeps each host to its own directory; its key goes in the subaccount home's
# `.ssh/authorized_keys`.
{
  config,
  lib,
  pkgs,
  ...
}:
let
  cfg = config.services.cryptMount;
in
{
  options.services.cryptMount.mounts = lib.mkOption {
    default = { };
    description = "Encrypted SFTP mounts, one systemd service `crypt-mount-<name>` each.";
    type = lib.types.attrsOf (
      lib.types.submodule {
        options = {
          host = lib.mkOption {
            type = lib.types.str;
            example = "u123456.your-storagebox.de";
          };
          port = lib.mkOption {
            type = lib.types.port;
            default = 23;
          };
          user = lib.mkOption {
            type = lib.types.str;
            example = "u123456";
          };
          remotePath = lib.mkOption {
            type = lib.types.str;
            default = "crypt";
            description = "Directory on the remote that holds the encrypted files.";
          };
          knownHosts = lib.mkOption {
            type = lib.types.str;
            description = "known_hosts lines for the remote, `[host]:port` form for a port other than 22.";
          };
          hostKeyAlgorithms = lib.mkOption {
            type = lib.types.str;
            default = "ssh-ed25519";
            description = "Host key types to accept, space-separated; each needs a line in `knownHosts`.";
          };
          sshKeyFile = lib.mkOption {
            type = lib.types.path;
            description = "Private SSH key the remote accepts.";
          };
          passwordFile = lib.mkOption {
            type = lib.types.path;
            description = ''
              rclone crypt `password`, already `rclone obscure`d. Losing it, or
              the salt, loses every file on the remote.
            '';
          };
          saltFile = lib.mkOption {
            type = lib.types.path;
            description = "rclone crypt `password2`, already `rclone obscure`d.";
          };
          mountPoint = lib.mkOption {
            type = lib.types.str;
            example = "/mnt/box";
          };
          owner = lib.mkOption {
            type = lib.types.str;
            description = ''
              User that owns every file under the mount point. Files are mode
              0770 and the kernel checks it (`--default-permissions`): the
              owner and `group` get in, nobody else, root aside.
            '';
          };
          group = lib.mkOption {
            type = lib.types.str;
          };
          directories = lib.mkOption {
            type = lib.types.listOf lib.types.str;
            default = [ ];
            description = "Directories made under the mount point once it is up.";
          };
          cacheMaxSize = lib.mkOption {
            type = lib.types.str;
            default = "5G";
            description = ''
              Upper bound of the local VFS cache, which holds what was read
              and what waits for upload. Writes beyond it still wait here, so
              keep this under the free space of /var/cache.
            '';
          };
        };
      }
    );
  };

  config = lib.mkIf (cfg.mounts != { }) {
    systemd.services = lib.mapAttrs' (
      name: m:
      lib.nameValuePair "crypt-mount-${name}" {
        description = "rclone crypt mount of ${m.user}@${m.host} at ${m.mountPoint}";
        wantedBy = [ "multi-user.target" ];
        wants = [ "network-online.target" ];
        after = [ "network-online.target" ];
        path = [
          pkgs.fuse3
          pkgs.coreutils
          pkgs.getent
        ];
        environment = {
          RCLONE_CONFIG = "/dev/null";
          RCLONE_CONFIG_BOX_TYPE = "sftp";
          RCLONE_CONFIG_BOX_HOST = m.host;
          RCLONE_CONFIG_BOX_PORT = toString m.port;
          RCLONE_CONFIG_BOX_USER = m.user;
          RCLONE_CONFIG_BOX_KNOWN_HOSTS_FILE = toString (pkgs.writeText "crypt-mount-${name}-known-hosts" m.knownHosts);
          # Go's known_hosts check fails with "key mismatch" when the server
          # offers a key type the file does not list.
          RCLONE_CONFIG_BOX_HOST_KEY_ALGORITHMS = m.hostKeyAlgorithms;
          RCLONE_CONFIG_CRYPT_TYPE = "crypt";
          RCLONE_CONFIG_CRYPT_REMOTE = "box:${m.remotePath}";
        };
        serviceConfig = {
          Type = "notify";
          LoadCredential = [
            "key:${m.sshKeyFile}"
            "password:${m.passwordFile}"
            "salt:${m.saltFile}"
          ];
          CacheDirectory = "crypt-mount/${name}";
          # rclone refuses a non-empty mount point. Empty directories left
          # there (a tmpfiles rule for a path inside the mount, say) go; a
          # file stops the mount rather than being hidden under it.
          ExecStartPre = [
            "${pkgs.coreutils}/bin/mkdir -p ${m.mountPoint}"
            "${pkgs.findutils}/bin/find ${m.mountPoint} -mindepth 1 -depth -type d -empty -delete"
          ];
          ExecStop = "${pkgs.fuse3}/bin/fusermount3 -uz ${m.mountPoint}";
          ExecStartPost = lib.mkIf (m.directories != [ ]) (
            "${pkgs.coreutils}/bin/mkdir -p "
            + lib.concatMapStringsSep " " (d: lib.escapeShellArg "${m.mountPoint}/${d}") m.directories
          );
          Restart = "on-failure";
          RestartSec = 10;
        };
        script = ''
          export RCLONE_CONFIG_BOX_KEY_FILE="$CREDENTIALS_DIRECTORY/key"
          RCLONE_CONFIG_CRYPT_PASSWORD="$(cat "$CREDENTIALS_DIRECTORY/password")"
          RCLONE_CONFIG_CRYPT_PASSWORD2="$(cat "$CREDENTIALS_DIRECTORY/salt")"
          export RCLONE_CONFIG_CRYPT_PASSWORD RCLONE_CONFIG_CRYPT_PASSWORD2
          exec ${lib.getExe pkgs.rclone} mount crypt: ${m.mountPoint} \
            --allow-other \
            --default-permissions \
            --uid "$(id -u ${m.owner})" --gid "$(getent group ${m.group} | cut -d: -f3)" \
            --umask 007 \
            --vfs-cache-mode full \
            --vfs-cache-max-size ${m.cacheMaxSize} \
            --cache-dir "$CACHE_DIRECTORY"
        '';
      }
    ) cfg.mounts;
  };
}
