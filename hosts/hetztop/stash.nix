# Stash at stash.snurr.lillecarl.com, behind the gate (./default.nix), whose
# Dex login is the one HeyCarl uses.
#
# Stash reads its library from local paths only. The library lives on the
# storage box croshome-hel1 (BX11, hel1, id 718137), in the home directory
# `stash/` of subaccount u736480-sub1, mounted through rclone crypt. The
# subaccount sees only that directory; the main account's key is in admin.yaml
# and never on a host. The database and cache stay on local disk: SQLite over
# FUSE is unsafe. Generated previews and blobs go to the box, since this disk
# is small.
{ config, ... }:
let
  cfg = config.services.stash;
  box = "/mnt/stash";
  owned = {
    owner = config.services.stash.user;
    inherit (config.services.stash) group;
  };
in
{
  sops.secrets = {
    storagebox-stash-ssh-key = { };
    storagebox-stash-crypt-password = { };
    storagebox-stash-crypt-salt = { };
    stash-jwt-secret = owned;
    stash-session-key = owned;
    dex-client-stash = { };
  };

  services.cryptMount.mounts.stash = {
    host = "u736480.your-storagebox.de";
    user = "u736480-sub1";
    knownHosts = builtins.readFile ./storagebox-hel1.known_hosts;
    sshKeyFile = config.sops.secrets.storagebox-stash-ssh-key.path;
    passwordFile = config.sops.secrets.storagebox-stash-crypt-password.path;
    saltFile = config.sops.secrets.storagebox-stash-crypt-salt.path;
    mountPoint = box;
    inherit (owned) owner group;
    directories = [
      "library"
      "generated"
      "blobs"
    ];
  };

  systemd.services.stash = {
    requires = [ "crypt-mount-stash.service" ];
    after = [ "crypt-mount-stash.service" ];
  };

  # No stash login: stash has no OIDC, so the gate's Dex login is the only
  # one, and only Carl's address passes it. Stash takes the client address
  # from the first X-Forwarded-For entry, which nginx sets and a client cannot
  # forge, so it sees a public address with no login and would answer 403;
  # `public_whitelist` lets every address through. That is safe only because
  # `exclusivePort` lets nothing but the gate open 127.0.0.1:9999.
  services.stash = {
    enable = true;
    # The allow-list and bind address above must not drift: config.yml is
    # rewritten from these settings at every start, and a change in the UI
    # lasts until the next restart.
    mutableSettings = false;
    jwtSecretKeyFile = config.sops.secrets.stash-jwt-secret.path;
    sessionStoreKeyFile = config.sops.secrets.stash-session-key.path;
    settings = {
      host = "127.0.0.1";
      stash = [ { path = "${box}/library"; } ];
      generated = "${box}/generated";
      blobs_path = "${box}/blobs";
      public_whitelist = [
        "0.0.0.0/0"
        "::/0"
      ];
    };
  };

  services.gate.apps.stash = {
    upstream = "http://127.0.0.1:${toString cfg.settings.port}";
    clientSecretFile = config.sops.secrets.dex-client-stash.path;
    allowedEmails = [ config.services.gate.idp.email ];
    exclusivePort = cfg.settings.port;
  };
}
