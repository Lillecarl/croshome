# Stash at stash.lillecarl.com, behind the gate (./default.nix), whose
# Dex login is the one HeyCarl uses.
#
# Stash reads its library from local paths only. The library lives on the
# storage box croshome-hel1 (BX11, hel1, id 718137), in the home directory
# `stash/` of subaccount u736480-sub1, mounted through rclone crypt. The
# subaccount sees only that directory; the main account's key is in admin.yaml
# and never on a host. The database and cache stay on local disk: SQLite over
# FUSE is unsafe. Generated previews and blobs go to the box, since this disk
# is small.
#
# Adding content: lillecarl is in the stash group (./default.nix), which the
# mount admits. `stash-add FILE... [--into SUBDIR]` as lillecarl moves the
# files into the library and starts a scan. Stash does not watch its library,
# so files put there another way (rsync to /mnt/stash/library/) need a bare
# `stash-add`, or wait for the hourly scan.
{ config, pkgs, ... }:
let
  cfg = config.services.stash;
  box = "/mnt/stash";
  scan = "stash-scan.service";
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
    # The scan below asks stash's API itself.
    exclusivePortUsers = [ cfg.user ];
  };

  systemd.services.stash-scan = {
    description = "Ask Stash to scan its library";
    requires = [ "stash.service" ];
    after = [ "stash.service" ];
    serviceConfig = {
      Type = "oneshot";
      User = cfg.user;
      Group = cfg.group;
      # Queues the scan as a Stash job and returns its id.
      ExecStart = ''
        ${pkgs.curl}/bin/curl --fail --silent --show-error \
          --header "Content-Type: application/json" \
          --data '{"query": "mutation { metadataScan(input: {}) }"}' \
          http://127.0.0.1:${toString cfg.settings.port}/graphql
      '';
    };
  };
  systemd.timers.stash-scan = {
    wantedBy = [ "timers.target" ];
    timerConfig.OnCalendar = "hourly";
  };

  security.polkit.extraConfig = ''
    polkit.addRule(function(action, subject) {
      if (action.id == "org.freedesktop.systemd1.manage-units" &&
          action.lookup("unit") == "${scan}" &&
          action.lookup("verb") == "start" &&
          subject.user == "lillecarl") {
        return polkit.Result.YES;
      }
    });
  '';

  environment.systemPackages = [
    (pkgs.writers.writePython3Bin "stash-add" {
      flakeIgnore = [ "E501" ];
    } (builtins.readFile ./stash-add.py))
  ];
}
