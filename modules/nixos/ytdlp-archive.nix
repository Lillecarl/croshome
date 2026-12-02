# Archive a playlist with yt-dlp on a timer: each run fetches what the
# download archive does not list yet, so a run after the first only fetches
# new entries. A run stops after `maxDownloads`, so a long backfill spreads
# over several runs instead of one burst at the site.
{
  config,
  lib,
  pkgs,
  ...
}:
let
  cfg = config.services.ytdlpArchive;
in
{
  options.services.ytdlpArchive = lib.mkOption {
    default = { };
    description = "Playlists archived with yt-dlp, one timer `ytdlp-archive-<name>` each.";
    type = lib.types.attrsOf (
      lib.types.submodule {
        options = {
          url = lib.mkOption {
            type = lib.types.str;
            example = "https://soundcloud.com/artist/sets/name";
          };
          outputDir = lib.mkOption {
            type = lib.types.str;
            description = "Directory the files land in; `outputTemplate` is relative to it.";
          };
          outputTemplate = lib.mkOption {
            type = lib.types.str;
            default = "%(title)s [%(id)s].%(ext)s";
            description = "yt-dlp output template.";
          };
          group = lib.mkOption {
            type = lib.types.str;
            description = "Group that may write `outputDir`; the service joins it.";
          };
          format = lib.mkOption {
            type = lib.types.str;
            default = "bestaudio";
          };
          maxDownloads = lib.mkOption {
            type = lib.types.ints.positive;
            default = 20;
            description = "Downloads per run.";
          };
          schedule = lib.mkOption {
            type = lib.types.str;
            default = "daily";
            description = "systemd OnCalendar expression.";
          };
          extraArgs = lib.mkOption {
            type = lib.types.listOf lib.types.str;
            default = [ ];
          };
          after = lib.mkOption {
            type = lib.types.listOf lib.types.str;
            default = [ ];
            description = "Units that make outputDir available, such as a mount; the run requires them.";
          };
        };
      }
    );
  };

  config = lib.mkIf (cfg != { }) {
    systemd.services = lib.mapAttrs' (
      name: a:
      lib.nameValuePair "ytdlp-archive-${name}" {
        description = "Archive ${a.url} with yt-dlp";
        wants = [ "network-online.target" ];
        requires = a.after;
        after = [ "network-online.target" ] ++ a.after;
        path = [ pkgs.ffmpeg-headless ];
        serviceConfig = {
          Type = "oneshot";
          DynamicUser = true;
          SupplementaryGroups = [ a.group ];
          StateDirectory = "ytdlp-archive/${name}";
          CacheDirectory = "ytdlp-archive/${name}";
          ReadWritePaths = [ a.outputDir ];
          # yt-dlp exits 101 when --max-downloads stops it: a full run.
          SuccessExitStatus = [ 101 ];
          UMask = "0007";
          NoNewPrivileges = true;
          PrivateTmp = true;
          PrivateDevices = true;
          ProtectSystem = "strict";
          ProtectHome = true;
          ProtectKernelTunables = true;
          ProtectKernelModules = true;
          ProtectControlGroups = true;
          RestrictAddressFamilies = [
            "AF_INET"
            "AF_INET6"
            "AF_UNIX"
          ];
          RestrictNamespaces = true;
          LockPersonality = true;
          SystemCallArchitectures = "native";
        };
        script = ''
          exec ${lib.getExe pkgs.yt-dlp} \
            --download-archive "$STATE_DIRECTORY/archive.txt" \
            --max-downloads ${toString a.maxDownloads} \
            --format ${lib.escapeShellArg a.format} \
            --paths "home:${a.outputDir}" --paths "temp:$CACHE_DIRECTORY" \
            --output ${lib.escapeShellArg a.outputTemplate} \
            --embed-metadata --embed-thumbnail \
            --sleep-requests 1 --sleep-interval 5 --max-sleep-interval 20 \
            --no-progress --no-overwrites \
            ${lib.escapeShellArgs a.extraArgs} \
            ${lib.escapeShellArg a.url}
        '';
      }
    ) cfg;

    systemd.timers = lib.mapAttrs' (
      name: a:
      lib.nameValuePair "ytdlp-archive-${name}" {
        wantedBy = [ "timers.target" ];
        timerConfig = {
          OnCalendar = a.schedule;
          RandomizedDelaySec = "30m";
          Persistent = true;
        };
      }
    ) cfg;
  };
}
