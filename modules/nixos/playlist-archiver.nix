# Archive playlists with playlist-archiver (yt-dlp as a library, state in
# SQLite) on a timer. One process works through the playlists one after
# another, so a site sees one client at a time. `playlist-archiver status
# --state /var/lib/playlist-archiver/state.db` reads what is archived.
{
  config,
  lib,
  pkgs,
  ...
}:
let
  cfg = config.services.playlistArchiver;
  stateDir = "/var/lib/playlist-archiver";
  cacheDir = "/var/cache/playlist-archiver";

  configFile = pkgs.writeText "playlist-archiver.json" (
    builtins.toJSON {
      cache_dir = cacheDir;
      max_attempts = cfg.maxAttempts;
      playlists = lib.mapAttrsToList (name: p: {
        inherit name;
        inherit (p) url format;
        output_dir = p.outputDir;
        output_template = p.outputTemplate;
        max_downloads = p.maxDownloads;
        title_pattern = p.titlePattern;
        track_pattern = p.trackPattern;
        album = p.album;
        album_artist = p.albumArtist;
      }) cfg.playlists;
    }
  );
in
{
  options.services.playlistArchiver = {
    package = lib.mkPackageOption pkgs "playlist-archiver" { };

    schedule = lib.mkOption {
      type = lib.types.str;
      default = "daily";
      description = "systemd OnCalendar expression for a run of every playlist.";
    };

    user = lib.mkOption {
      type = lib.types.str;
      description = ''
        User the run is: the owner of every outputDir. A mount that checks
        modes (crypt-mount) lets only the owner set the mode yt-dlp sets on
        a moved file.
      '';
    };

    group = lib.mkOption { type = lib.types.str; };

    after = lib.mkOption {
      type = lib.types.listOf lib.types.str;
      default = [ ];
      description = "Units that make the outputDirs available, such as mounts; a run requires them.";
    };

    readWritePaths = lib.mkOption {
      type = lib.types.listOf lib.types.str;
      default = lib.mapAttrsToList (_: p: p.outputDir) cfg.playlists;
      defaultText = lib.literalExpression "every playlist's outputDir";
      description = ''
        Paths the run may write. On a FUSE mount, name the mount point, not a
        directory inside it: the kernel drops a bind mount on a FUSE directory
        when the FUSE server invalidates that directory, and the path is then
        read-only.
      '';
    };

    maxAttempts = lib.mkOption {
      type = lib.types.ints.positive;
      default = 3;
      description = "Runs that may fail an entry before it is left alone.";
    };

    playlists = lib.mkOption {
      default = { };
      description = "Playlists to archive, by name; they run in name order.";
      type = lib.types.attrsOf (
        lib.types.submodule {
          options = {
            url = lib.mkOption { type = lib.types.str; };
            outputDir = lib.mkOption { type = lib.types.str; };
            outputTemplate = lib.mkOption {
              type = lib.types.str;
              default = "%(title)s [%(id)s].%(ext)s";
            };
            format = lib.mkOption {
              type = lib.types.str;
              default = "bestaudio";
            };
            maxDownloads = lib.mkOption {
              type = lib.types.ints.positive;
              default = 20;
              description = "Downloads a run may try, failures included.";
            };
            titlePattern = lib.mkOption {
              type = lib.types.nullOr lib.types.str;
              default = null;
              description = "Only entries whose title matches (Python regex, any case) are archived.";
            };
            trackPattern = lib.mkOption {
              type = lib.types.nullOr lib.types.str;
              default = null;
              description = "Python regex with a group `track`: the track number from the title.";
            };
            album = lib.mkOption {
              type = lib.types.nullOr lib.types.str;
              default = null;
            };
            albumArtist = lib.mkOption {
              type = lib.types.nullOr lib.types.str;
              default = null;
            };
          };
        }
      );
    };
  };

  config = lib.mkIf (cfg.playlists != { }) {
    systemd.services.playlist-archiver = {
      description = "Archive playlists with yt-dlp";
      wants = [ "network-online.target" ];
      requires = cfg.after;
      after = [ "network-online.target" ] ++ cfg.after;
      serviceConfig = {
        Type = "oneshot";
        ExecStart = "${lib.getExe cfg.package} -v run --config ${configFile} --state ${stateDir}/state.db";
        User = cfg.user;
        Group = cfg.group;
        StateDirectory = "playlist-archiver";
        CacheDirectory = "playlist-archiver";
        # systemd splits this setting at spaces; quotes keep "Drumcode Radio" one path.
        ReadWritePaths = map (p: ''"${p}"'') cfg.readWritePaths;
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
    };

    systemd.timers.playlist-archiver = {
      wantedBy = [ "timers.target" ];
      timerConfig = {
        OnCalendar = cfg.schedule;
        RandomizedDelaySec = "30m";
        Persistent = true;
      };
    };
  };
}
