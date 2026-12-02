# Archive playlists with yt-dlp on one timer. Each run fetches what a
# playlist's download archive does not list yet, so a run after the first
# only fetches new entries, and it stops after `maxDownloads`, so a long
# backfill spreads over several runs.
#
# The playlists run one after another, never at once: one timer starts
# `ytdlp-archive.service`, which pulls in every playlist's unit, and each is
# ordered after the one before it by name. One site sees one client at a
# time. A failed playlist does not stop the next.
{
  config,
  lib,
  pkgs,
  ...
}:
let
  cfg = config.services.ytdlpArchive;
  names = lib.sort builtins.lessThan (lib.attrNames cfg.playlists);
  unit = name: "ytdlp-archive-${name}.service";
in
{
  options.services.ytdlpArchive = {
    schedule = lib.mkOption {
      type = lib.types.str;
      default = "daily";
      description = "systemd OnCalendar expression for the run of every playlist.";
    };

    playlists = lib.mkOption {
      default = { };
      description = "Playlists archived with yt-dlp, one unit `ytdlp-archive-<name>` each.";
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
            user = lib.mkOption {
              type = lib.types.str;
              description = ''
                User the run is, the owner of `outputDir`. Not a dynamic user
                in the owner's group: yt-dlp moves a finished file across file
                systems and then sets its mode, which a mount that checks
                modes (crypt-mount) allows only the owner.
              '';
            };
            group = lib.mkOption {
              type = lib.types.str;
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
  };

  config = lib.mkIf (cfg.playlists != { }) {
    systemd.services = {
      ytdlp-archive = {
        description = "Archive every yt-dlp playlist, one after another";
        wants = map unit names;
        serviceConfig = {
          Type = "oneshot";
          ExecStart = "${pkgs.coreutils}/bin/true";
        };
      };
    }
    // lib.listToAttrs (
      lib.imap0 (
        i: name:
        let
          a = cfg.playlists.${name};
        in
        lib.nameValuePair "ytdlp-archive-${name}" {
          description = "Archive ${a.url} with yt-dlp";
          wants = [ "network-online.target" ];
          requires = a.after;
          after = [
            "network-online.target"
          ]
          ++ a.after
          ++ lib.optional (i > 0) (unit (lib.elemAt names (i - 1)));
          path = [ pkgs.ffmpeg-headless ];
          serviceConfig = {
            Type = "oneshot";
            User = a.user;
            Group = a.group;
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
          # A file that failed to reach outputDir stays in the cache, and on a
          # small disk those add up; nothing in it outlives a run.
          script = ''
            ${pkgs.findutils}/bin/find "$CACHE_DIRECTORY" -mindepth 1 -delete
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
      ) names
    );

    systemd.timers.ytdlp-archive = {
      wantedBy = [ "timers.target" ];
      timerConfig = {
        OnCalendar = cfg.schedule;
        RandomizedDelaySec = "30m";
        Persistent = true;
      };
    };
  };
}
