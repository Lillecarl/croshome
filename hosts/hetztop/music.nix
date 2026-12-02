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
      "library/Drumcode/Drumcode Radio"
    ];
  };

  # Carl copies music into the library by hand; the mount admits owner and
  # group only.
  users.users.lillecarl.extraGroups = [ cfg.group ];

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

  # DJ radio shows from SoundCloud, AAC at 160 kbps as published, not
  # re-encoded, about 72 MB an episode. Every 6 hours, one show after the
  # other, 25 episodes at most each, so the first backfill (~355 + ~700)
  # takes a couple of weeks.
  services.playlistArchiver = {
    inherit (cfg) user group;
    after = [ "crypt-mount-music.service" ];
    # rclone invalidates idle directories, which detaches a bind mount on
    # one: the Drumcode Radio folder went read-only an hour into a run.
    readWritePaths = [ box ];
    schedule = "00/6:00";
    playlists.clapcast = {
      url = "https://soundcloud.com/claptone/sets/clapcast";
      outputDir = "${box}/library/Claptone/Clapcast";
      format = "hls_aac_160k/bestaudio";
      maxDownloads = 25;
      trackPattern = "^clapcast #(?P<track>\\d+)";
      # The album tag the first episodes got from the playlist's name; the
      # same here keeps every episode in one Navidrome album.
      album = "CLAPCAST";
      albumArtist = "Claptone";
    };
    # The profile also lists reposts and a whole set of other tracks; only
    # the episodes, titled "DCR801 - ...", are kept.
    playlists.drumcode-radio = {
      url = "https://soundcloud.com/drumcoderadio";
      outputDir = "${box}/library/Drumcode/Drumcode Radio";
      format = "hls_aac_160k/bestaudio";
      maxDownloads = 25;
      titlePattern = "^DCR\\d+";
      trackPattern = "^DCR(?P<track>\\d+)";
      album = "Drumcode Radio";
      albumArtist = "Drumcode Radio";
    };
  };

  services.gate.apps.music = {
    upstream = "http://127.0.0.1:${toString cfg.settings.Port}";
    clientSecretFile = config.sops.secrets.dex-client-music.path;
    allowedEmails = [ config.services.gate.idp.email ];
    publicRoutes = [ "^/rest/" ];
    exclusivePort = cfg.settings.Port;
  };
}
