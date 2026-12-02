# Navidrome at music.lillecarl.com, a Subsonic-API music server, behind the
# gate's Dex login. Its library lives on storage box croshome-hel1, in the
# home `music/` of subaccount u736480-sub2, mounted through rclone crypt
# (same shape as ./stash.nix). The database and cache stay on local disk.
#
# Two ways in:
# - The web UI, behind Dex. The gate passes X-Forwarded-Preferred-Username,
#   and Navidrome logs that user in; the first such login creates the user,
#   as admin. nginx strips that header from every client request, so only
#   the gate can set it.
# - /rest/, the Subsonic API, past the gate: apps cannot do a Dex login.
#   Navidrome checks its own password there. Set it once in Navidrome's
#   personal settings; a user the header created can set one without a
#   current password.
{ config, lib, ... }:
let
  cfg = config.services.navidrome;
  box = "/mnt/music";
in
{
  sops.secrets = {
    storagebox-music-ssh-key = { };
    storagebox-music-crypt-password = { };
    storagebox-music-crypt-salt = { };
    dex-client-music = { };
  };

  services.cryptMount.mounts.music = {
    host = "u736480.your-storagebox.de";
    user = "u736480-sub2";
    knownHosts = builtins.readFile ./storagebox-hel1.known_hosts;
    sshKeyFile = config.sops.secrets.storagebox-music-ssh-key.path;
    passwordFile = config.sops.secrets.storagebox-music-crypt-password.path;
    saltFile = config.sops.secrets.storagebox-music-crypt-salt.path;
    mountPoint = box;
    owner = cfg.user;
    inherit (cfg) group;
    directories = [
      "library"
      "library/Claptone/Clapcast"
    ];
  };

  systemd.services.navidrome = {
    requires = [ "crypt-mount-music.service" ];
    after = [ "crypt-mount-music.service" ];
  };
  # The module makes MusicFolder with tmpfiles, which runs at boot before the
  # mount: the directory lands on local disk and rclone refuses to mount
  # over a non-empty /mnt/music. The mount makes `library` itself.
  systemd.tmpfiles.settings.navidromeDirs.${cfg.settings.MusicFolder} = lib.mkForce { };

  services.navidrome = {
    enable = true;
    settings = {
      Address = "127.0.0.1";
      Port = 4533;
      MusicFolder = "${box}/library";
      EnableInsightsCollector = false;
      # The file watcher may miss writes on the FUSE mount; a scan finds them.
      Scanner.Schedule = "@every 1h";
      ExtAuth = {
        # The gate on loopback; `exclusivePort` lets nothing else connect.
        TrustedSources = "127.0.0.1/32";
        UserHeader = "X-Forwarded-Preferred-Username";
      };
    };
  };

  # Claptone's Clapcast, from SoundCloud: AAC at 160 kbps as published, not
  # re-encoded, about 72 MB an episode. Every 6 hours, 25 at most a run, so
  # the first backfill of ~355 takes a few days.
  services.ytdlpArchive.clapcast = {
    url = "https://soundcloud.com/claptone/sets/clapcast";
    outputDir = "${box}/library/Claptone/Clapcast";
    inherit (cfg) group;
    after = [ "crypt-mount-music.service" ];
    format = "hls_aac_160k/bestaudio";
    maxDownloads = 25;
    schedule = "00/6:00";
    extraArgs = [
      # "CLAPCAST #587" -> track 587. The album tag is the playlist's name,
      # CLAPCAST, so Navidrome lists every episode under one album.
      "--parse-metadata"
      "title:(?i)^clapcast #(?P<track_number>\\d+)"
      # The date tag as 2026-10-28; yt-dlp's default is 20261028.
      "--parse-metadata"
      "%(upload_date>%Y-%m-%d)s:%(meta_date)s"
      "--postprocessor-args"
      "FFmpegMetadata:-metadata album_artist=Claptone"
    ];
  };

  services.gate.apps.music = {
    upstream = "http://127.0.0.1:${toString cfg.settings.Port}";
    clientSecretFile = config.sops.secrets.dex-client-music.path;
    allowedEmails = [ config.services.gate.idp.email ];
    publicRoutes = [ "^/rest/" ];
    exclusivePort = cfg.settings.Port;
  };
}
