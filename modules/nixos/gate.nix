# The front door for the apps this host serves: one identity provider, and one
# gate in front of every app.
#
#   dex.<baseDomain>      the identity provider (dex)
#   <name>.<baseDomain>   an app, reachable only through its own gate
#
# A gate is an oauth2-proxy instance that acts as the app's public face, not a
# forward-auth checker behind some other proxy. That is the whole point of the
# shape: oauth2-proxy proxies the request itself, so the front door and the
# login are one thing and there is no second path to the app that skips it. A
# forward-auth setup would leave the app reachable for anyone who found its
# port and skipped the proxy.
#
# The app is therefore expected to listen on loopback, and nothing else. What
# makes it unreachable is that it has no public address, not that it is polite
# enough to check a header. nginx terminates TLS with one wildcard certificate,
# which security.acme gets over DNS-01:
#
#   internet :443 -> nginx (TLS) -> 127.0.0.1:<gate> -> oauth2-proxy
#     -> 127.0.0.1:<app> (or a static file, or dex)
#
# Everything the gates need from dex arrives through `idp`, and dex is this
# module's too: registering an app here registers its OAuth2 client there and
# hands it the same client secret the gate authenticates with.
{
  config,
  lib,
  pkgs,
  ...
}:
let
  cfg = config.services.gate;

  # Gate ports come from the sorted app names, so two apps can never be handed
  # the same one and evaluation stays a pure function of the configuration. The
  # cost is that adding an app may move the port of every app after it in the
  # sort, and those gates restart; with a handful of apps that is cheaper than
  # a number in each app's block to get wrong.
  appNames = lib.sort builtins.lessThan (lib.attrNames cfg.apps);
  gatePort = name: 4180 + lib.lists.findFirstIndex (n: n == name) 0 appNames;

  # Cookie names have to be one token, and an app name is a DNS label: dashes
  # are legal there and not in a cookie name.
  cookieName = name: "_oauth2_" + lib.replaceStrings [ "-" ] [ "_" ] name;

  issuerUrl = "https://dex.${cfg.baseDomain}";

  # The one secret dex takes inline instead of by file: `staticPasswords.hash`
  # has no secretFile counterpart the way a client secret has. The generated
  # config keeps this string and a script replaces it under /run before dex
  # starts, so the store copy holds no secret -- see the dex service below.
  passwordHashPlaceholder = "@@password-hash@@";

  # proxy_set_header in a location replaces every inherited one, so this is
  # the whole set. X-Forwarded-For is the connecting address alone: whatever
  # the client sent is dropped, not appended to.
  gateProxyHeaders = ''
    proxy_http_version 1.1;
    proxy_set_header Host $host;
    proxy_set_header X-Real-IP $remote_addr;
    proxy_set_header X-Forwarded-For $remote_addr;
    proxy_set_header X-Forwarded-Proto $scheme;
    proxy_set_header X-Forwarded-Host $host;
    # Only the gate may name the user, after a Dex login. A client's own copy
    # would reach the app on a publicRoutes path, which the gate passes on
    # untouched, and an app that trusts these headers (Navidrome does, on
    # its API too) would log the client in. An empty value drops the header.
    proxy_set_header X-Forwarded-User "";
    proxy_set_header X-Forwarded-Email "";
    proxy_set_header X-Forwarded-Groups "";
    proxy_set_header X-Forwarded-Preferred-Username "";
    proxy_set_header X-Forwarded-Access-Token "";
    proxy_set_header Upgrade $http_upgrade;
    proxy_set_header Connection $gate_connection_upgrade;
    # Video streams and long downloads pass straight through.
    proxy_buffering off;
    proxy_request_buffering off;
    proxy_read_timeout 1h;
    client_max_body_size 64m;
  '';
in
{
  # Every virtual host on the machine redirects with 307, not nixpkgs' 301:
  # a browser caches a permanent redirect with no expiry, so a wrong one
  # outlives its fix. 307 also keeps the method, so a POST stays a POST.
  options.services.nginx.virtualHosts = lib.mkOption {
    type = lib.types.attrsOf (
      lib.types.submodule {
        config.redirectCode = lib.mkIf cfg.enable (lib.mkDefault 307);
      }
    );
  };

  options.services.gate = {
    enable = lib.mkEnableOption "the identity-provider gate in front of hosted apps";

    baseDomain = lib.mkOption {
      type = lib.types.str;
      example = "example.com";
      description = ''
        The base every public name is built from: an app called `app` is served
        at `app.<baseDomain>` and the identity provider at `dex.<baseDomain>`.

        Both have to resolve to this host, which is the one thing this module
        cannot arrange. A wildcard record for `*.<baseDomain>` covers the apps
        as they are added; `dex.<baseDomain>` needs its own if it does not.
      '';
    };

    openFirewall = lib.mkOption {
      type = lib.types.bool;
      default = true;
      description = ''
        Open TCP 80 and 443 on every interface. Turn it off on a host where
        another service owns 443 on some address, or where an interface must
        not reach 443, and open the gate's addresses in the host's own rules.
      '';
    };

    acmeEmail = lib.mkOption {
      type = lib.types.str;
      description = ''
        The address Let's Encrypt records for the account it issues the
        certificates under, and where it writes about an expiring one.
      '';
    };

    acme = {
      dnsProvider = lib.mkOption {
        type = lib.types.str;
        default = "cloudflare";
        description = "lego DNS provider for the DNS-01 challenge of every certificate.";
      };
      credentialFiles = lib.mkOption {
        type = lib.types.attrsOf lib.types.path;
        description = ''
          lego credential files for `dnsProvider`, as `security.acme`'s
          `credentialFiles` takes them. For Cloudflare, a token with DNS Edit
          and Zone Read on the zone: `CLOUDFLARE_DNS_API_TOKEN_FILE`.
        '';
        example = lib.literalExpression ''{ CLOUDFLARE_DNS_API_TOKEN_FILE = "/run/secrets/cf-token"; }'';
      };
    };

    cookieSecretFile = lib.mkOption {
      type = lib.types.path;
      description = ''
        File holding the key every gate encrypts its session cookie with.
        oauth2-proxy reads the file's bytes as the key itself -- not base64
        decoded -- and refuses anything that is not 16, 24 or 32 bytes long, so
        write 32 random printable characters and no trailing newline. A base64
        string of 32 bytes is 44 characters and is rejected at startup.

        One file for every gate is deliberate at this size. Each gate names its
        cookie after its app, so the cookies do not collide, and a person who
        knows one of these keys knows all of them only because they already had
        to read this file to get it.
      '';
      example = "/run/secrets/gate-cookie-secret";
    };

    idp = {
      email = lib.mkOption {
        type = lib.types.str;
        description = ''
          The address the one local login is known by. It is an identifier, not
          a mailbox: dex never sends mail, it is what is typed into the login
          form and what oauth2-proxy compares an allowed-app list against.
        '';
      };

      username = lib.mkOption {
        type = lib.types.str;
        description = ''
          The username that goes with `idp.email`, and the user id dex puts in
          the ID token. Changing it changes what an app sees in
          `X-Forwarded-User` and nothing else -- in particular it does not
          invalidate a session.
        '';
      };

      passwordHashFile = lib.mkOption {
        type = lib.types.path;
        description = ''
          File holding the bcrypt hash of the login password, as
          `mkpasswd -m bcrypt` prints it, and nothing else -- no trailing
          newline, since it is pasted into a YAML value.

          It is a secret and belongs on the sops ramdisk. Changing it means
          re-encrypting the file and restarting dex; nothing here notices on
          its own.
        '';
      };

      port = lib.mkOption {
        type = lib.types.port;
        default = 5556;
        description = ''
          Port dex listens on, on loopback. Its public address is
          `https://dex.<baseDomain>` whatever this is; nginx forwards here.
        '';
      };

      clients = lib.mkOption {
        type = lib.types.attrsOf (
          lib.types.submodule {
            options = {
              redirectURIs = lib.mkOption {
                type = lib.types.listOf lib.types.str;
                description = "Where dex may send a code back to.";
              };
              secretFile = lib.mkOption {
                type = lib.types.path;
                description = "The client secret, read by dex at start.";
              };
            };
          }
        );
        default = { };
        description = ''
          dex clients for apps that do OIDC themselves, with no gate in
          front. The attribute name is the client id. Such an app checks
          every request on its own; nothing here protects it.
        '';
      };
    };

    apps = lib.mkOption {
      type = lib.types.attrsOf (
        lib.types.submodule (
          { name, ... }:
          {
            options = {
              host = lib.mkOption {
                type = lib.types.str;
                default = "${name}.${cfg.baseDomain}";
                defaultText = lib.literalExpression ''"<name>.''${baseDomain}"'';
                description = ''
                  The app's public name. A name outside `baseDomain` needs its
                  own A record to this host; the wildcard does not cover it.
                '';
                example = "hey.example.com";
              };

              upstream = lib.mkOption {
                type = lib.types.str;
                description = ''
                  What the gate forwards an authenticated request to, in
                  oauth2-proxy's own syntax: `http://127.0.0.1:3000` for a
                  service, `file:///path` for a directory of static files, or
                  `static://200` for a placeholder that proves the gate works
                  before the app behind it exists.

                  A service here has to listen on loopback. Point this at
                  anything else and the gate is decoration.
                '';
                example = "http://127.0.0.1:3000";
              };

              clientSecretFile = lib.mkOption {
                type = lib.types.path;
                description = ''
                  File holding this app's OAuth2 client secret: 32 random bytes,
                  or any string, with no trailing newline. dex reads it when the
                  gate redirects a login here, and the gate reads it to redeem
                  that login, so both sides must be given this same file.
                '';
                example = "/run/secrets/dex-client-app";
              };

              allowedEmails = lib.mkOption {
                type = lib.types.listOf lib.types.str;
                default = [ ];
                description = ''
                  Addresses allowed through this app's gate, one per line in the
                  list. Empty means any account dex knows, which on a dex with
                  one password is one person anyway.

                  This is per app and not global on purpose: it is how a later
                  account can be given one app without being given all of them.
                '';
                example = [ "someone@example.com" ];
              };

              publicRoutes = lib.mkOption {
                type = lib.types.listOf lib.types.str;
                default = [ ];
                description = ''
                  Path regexes the gate passes on with no session
                  (`--skip-auth-route`). Each one is a second way into the app,
                  so the app must check its own secret on every such route.
                  Anchor them: an unanchored regex matches inside other paths.

                  They land on ExecStart, where systemd expands `$`, `%` and
                  `\`. Write `[.]` for a literal dot and no `$` at the end.
                '';
                example = [ "^/api/public/" ];
              };

              apiRoutes = lib.mkOption {
                type = lib.types.listOf lib.types.str;
                default = [ ];
                description = ''
                  Path regexes that get 401 instead of a redirect to dex when the
                  session is missing (`--api-route`). A script's fetch cannot
                  follow a redirect to another origin, so it needs the status.
                '';
                example = [ "^/api/" ];
              };

              groups = lib.mkOption {
                type = lib.types.listOf lib.types.str;
                default = [ ];
                description = ''
                  Extra groups for the gate's process, to open an upstream unix
                  socket (`unix:///run/app/app.sock`). A member of the group can
                  reach the app without the gate, so the group holds the gate.
                '';
              };

              exclusivePort = lib.mkOption {
                type = lib.types.nullOr lib.types.port;
                default = null;
                description = ''
                  The upstream's loopback TCP port, reachable from this gate
                  alone. The gate then runs as the fixed user `gate-<name>`,
                  and an OUTPUT rule rejects a connection to 127.0.0.1 or ::1
                  on this port from any other user, root included. For an app
                  with no login of its own, where loopback would otherwise be
                  a way around the gate.
                '';
                example = 9999;
              };

              exclusivePortUsers = lib.mkOption {
                type = lib.types.listOf lib.types.str;
                default = [ ];
                description = ''
                  Users besides the gate that may still open `exclusivePort`:
                  a job of the app's own, such as a scheduled scan. Each one
                  reaches the app with no login, so keep it to system users
                  nobody logs in as.
                '';
                example = [ "stash" ];
              };
            };
          }
        )
      );
      default = { };
      description = ''
        The apps on this host, by name. Each becomes `<name>.<baseDomain>`, an
        oauth2-proxy listening on a loopback port, and an OAuth2 client in dex.
      '';
    };
  };

  config = lib.mkIf cfg.enable {
    # Every certificate over DNS-01, so no name needs port 80 reachable, and
    # one wildcard covers dex and every app under baseDomain. A host's other
    # virtual hosts get theirs with `enableACME`, from these same defaults.
    security.acme = {
      acceptTerms = true;
      defaults = {
        email = cfg.acmeEmail;
        inherit (cfg.acme) dnsProvider credentialFiles;
        # lego waits for the TXT record through this resolver. Hetzner's kept
        # the challenge name as missing for the zone's negative TTL, and the
        # first order on dynhetz timed out after 2 minutes.
        dnsResolver = "1.1.1.1:53";
        reloadServices = [ "nginx.service" ];
      };
      certs.${cfg.baseDomain} = {
        domain = "*.${cfg.baseDomain}";
        inherit (config.services.nginx) group;
      };
    };

    services.nginx = {
      enable = true;
      recommendedTlsSettings = true;
      recommendedOptimisation = true;
      recommendedGzipSettings = true;
      # Not recommendedProxySettings: it sends `$proxy_add_x_forwarded_for`,
      # which appends to the header the client sent, and an app that reads
      # the first entry (stash does) would then trust a forged address. Each
      # location sets gateProxyHeaders instead.
      commonHttpConfig = ''
        # dex has one password per person and no lockout of its own, so its
        # sign-in form takes 10 attempts a minute per address. A GET has an
        # empty key, which nginx does not count.
        map $request_method $gate_login_key {
          POST $binary_remote_addr;
          default "";
        }
        limit_req_zone $gate_login_key zone=gate_login:10m rate=10r/m;
        limit_req_status 429;

        map $http_upgrade $gate_connection_upgrade {
          default upgrade;
          "" close;
        }
      '';
      virtualHosts = {
        # A name this host does not serve gets no certificate and no answer.
        "_" = {
          default = true;
          rejectSSL = true;
          locations."/".return = "444";
        };
        "dex.${cfg.baseDomain}" = {
          useACMEHost = cfg.baseDomain;
          forceSSL = true;
          locations."/" = {
            proxyPass = "http://127.0.0.1:${toString cfg.idp.port}";
            extraConfig = gateProxyHeaders;
          };
          # Not "/auth/": nginx answers a location with a trailing slash and
          # proxy_pass by redirecting /auth to /auth/, and dex has no page
          # there (404). The sign-in form posts to /auth/<connector>.
          locations."/auth" = {
            proxyPass = "http://127.0.0.1:${toString cfg.idp.port}";
            extraConfig = gateProxyHeaders + ''
              limit_req zone=gate_login burst=5 nodelay;
            '';
          };
        };
      }
      // lib.mapAttrs' (
        name: app:
        lib.nameValuePair app.host {
          useACMEHost = cfg.baseDomain;
          forceSSL = true;
          locations."/" = {
            proxyPass = "http://127.0.0.1:${toString (gatePort name)}";
            extraConfig = gateProxyHeaders;
          };
        }
      ) cfg.apps;
    };

    services.dex = {
      enable = true;
      settings = {
        issuer = issuerUrl;
        storage = {
          type = "sqlite3";
          config.file = "/var/lib/dex/dex.db";
        };
        web.http = "127.0.0.1:${toString cfg.idp.port}";
        # One password in dex's own database rather than a connector to
        # GitHub or Google: the account has to work when the network or the
        # upstream provider does not, and this host is the only thing that can
        # decide who gets in.
        enablePasswordDB = true;
        # dex asks every client to approve the identity it is handing over,
        # which for one person on one host is a click with nothing to decide.
        # This turns it off -- but oauth2-proxy hardcodes `approval_prompt=force`
        # in its authorization request, so the page still appears once per app
        # per login session. The setting is here for any other client.
        oauth2.skipApprovalScreen = true;
        staticPasswords = [
          {
            email = cfg.idp.email;
            hash = passwordHashPlaceholder;
            username = cfg.idp.username;
            userID = cfg.idp.username;
          }
        ];
        staticClients =
          lib.mapAttrsToList (name: app: {
            id = name;
            name = app.host;
            secretFile = app.clientSecretFile;
            redirectURIs = [ "https://${app.host}/oauth2/callback" ];
          }) cfg.apps
          ++ lib.mapAttrsToList (name: client: {
            id = name;
            inherit name;
            inherit (client) secretFile redirectURIs;
          }) cfg.idp.clients;
      };
    };

    systemd.services = {
      # sqlite, and dex runs as a dynamic user: without a state directory its
      # database has nowhere to live that survives a restart.
      #
      # The client secrets, and the password hash, are on the sops ramdisk
      # rather than under /etc so that nothing is decrypted onto a disk.
      # dex's own sandbox sees /nix/store, /etc and not much else -- and needs
      # no more than that, because the substitution below happens with `+`,
      # outside the sandbox.
      #
      # `+` runs this as root, after the unit's own step that installs the
      # generated config with its placeholder still in place. The hash never
      # exists anywhere but /run/dex, and nothing in the store holds it.
      dex.serviceConfig = {
        StateDirectory = "dex";
        ExecStartPre = lib.mkAfter [
          "+${pkgs.replace-secret}/bin/replace-secret ${passwordHashPlaceholder} ${cfg.idp.passwordHashFile} /run/dex/config.yaml"
        ];
      };
    }
    // lib.mapAttrs' (
      name: app:
      lib.nameValuePair "gate-${name}" {
        description = "OAuth2 gate in front of ${app.host}";
        wantedBy = [ "multi-user.target" ];
        # oauth2-proxy fetches discovery from the issuer before it listens, so
        # dex must be up first; the restart loop covers the race anyway.
        after = [
          "network.target"
          "dex.service"
        ];
        wants = [ "dex.service" ];
        serviceConfig = {
          # The OUTPUT rule of `exclusivePort` matches a uid, which a dynamic
          # user does not have until the unit starts.
          DynamicUser = app.exclusivePort == null;
          User = lib.mkIf (app.exclusivePort != null) "gate-${name}";
          Group = lib.mkIf (app.exclusivePort != null) "gate-${name}";
          SupplementaryGroups = app.groups;
          Restart = "on-failure";
          RestartSec = 2;
          # Both secrets arrive as systemd credentials, readable by the unit
          # and by nothing else, rather than as paths on a command line.
          LoadCredential = [
            "client-secret:${app.clientSecretFile}"
            "cookie-secret:${cfg.cookieSecretFile}"
          ]
          ++ lib.optionals (app.allowedEmails != [ ]) [
            "allowed-emails:${pkgs.writeText "gate-${name}-allowed-emails" (lib.concatLines app.allowedEmails)}"
          ];
          ExecStart = lib.concatStringsSep " " (
            [
              "${lib.getExe pkgs.oauth2-proxy}"
              "--provider=oidc"
              "--oidc-issuer-url=${issuerUrl}"
              "--client-id=${name}"
              "--client-secret-file=%d/client-secret"
              "--cookie-secret-file=%d/cookie-secret"
              "--cookie-name=${cookieName name}"
              "--cookie-secure=true"
              "--http-address=127.0.0.1:${toString (gatePort name)}"
              "--upstream=${app.upstream}"
              "--redirect-url=https://${app.host}/oauth2/callback"
              # nginx is in front, so the scheme and client address arrive in
              # X-Forwarded-* headers and are worth trusting: nginx sets them
              # from the connection, and a gate listens on loopback only.
              # Naming the proxy explicitly matters --
              # `--reverse-proxy` alone trusts every connecting address to set
              # those headers, which undoes the point of setting them.
              "--reverse-proxy=true"
              "--trusted-proxy-ip=127.0.0.1/32"
              "--trusted-proxy-ip=::1/128"
              "--pass-user-headers=true"
              "--skip-provider-button=true"
              "--silence-ping-logging=true"
              # dex's password database does not mark the address verified,
              # and the only issuer this trusts is the dex above.
              "--insecure-oidc-allow-unverified-email=true"
            ]
            ++ map (r: "--skip-auth-route=${lib.escapeShellArg r}") app.publicRoutes
            ++ map (r: "--api-route=${lib.escapeShellArg r}") app.apiRoutes
            ++ lib.optionals (app.allowedEmails == [ ]) [ "--email-domain=*" ]
            ++ lib.optionals (app.allowedEmails != [ ]) [
              "--authenticated-emails-file=%d/allowed-emails"
            ]
          );
          NoNewPrivileges = true;
          PrivateTmp = true;
          PrivateDevices = true;
          ProtectSystem = "strict";
          ProtectHome = true;
          ProtectKernelTunables = true;
          ProtectKernelModules = true;
          ProtectControlGroups = true;
          LockPersonality = true;
          MemoryDenyWriteExecute = true;
          RestrictAddressFamilies = [
            "AF_INET"
            "AF_INET6"
            "AF_UNIX"
          ];
          RestrictNamespaces = true;
          SystemCallArchitectures = "native";
        };
      }
    ) cfg.apps;

    users =
      let
        locked = lib.filterAttrs (_: app: app.exclusivePort != null) cfg.apps;
      in
      {
        users = lib.mapAttrs' (
          name: _:
          lib.nameValuePair "gate-${name}" {
            isSystemUser = true;
            group = "gate-${name}";
          }
        ) locked;
        groups = lib.mapAttrs' (name: _: lib.nameValuePair "gate-${name}" { }) locked;
      };

    # A chain of its own, so a firewall reload replaces these rules rather
    # than stacking a copy of them on OUTPUT each time.
    networking.firewall =
      let
        locked = lib.filterAttrs (_: app: app.exclusivePort != null) cfg.apps;
        rules =
          cmd: addr:
          lib.concatStrings (
            lib.mapAttrsToList (
              name: app:
              let
                match = "-o lo -d ${addr} -p tcp --dport ${toString app.exclusivePort}";
              in
              lib.concatMapStrings (user: ''
                ${cmd} -w -A gate-exclusive ${match} -m owner --uid-owner ${user} -j RETURN
              '') app.exclusivePortUsers
              + ''
                ${cmd} -w -A gate-exclusive ${match} \
                  -m owner ! --uid-owner gate-${name} -j REJECT --reject-with tcp-reset
              ''
            ) locked
          );
        setup = cmd: addr: ''
          ${cmd} -w -D OUTPUT -j gate-exclusive 2>/dev/null || true
          ${cmd} -w -F gate-exclusive 2>/dev/null || true
          ${cmd} -w -X gate-exclusive 2>/dev/null || true
          ${cmd} -w -N gate-exclusive
          ${rules cmd addr}
          ${cmd} -w -I OUTPUT -j gate-exclusive
        '';
        teardown = cmd: ''
          ${cmd} -w -D OUTPUT -j gate-exclusive 2>/dev/null || true
          ${cmd} -w -F gate-exclusive 2>/dev/null || true
          ${cmd} -w -X gate-exclusive 2>/dev/null || true
        '';
      in
      lib.mkMerge [
        # 80 only redirects to https.
        (lib.mkIf cfg.openFirewall {
          allowedTCPPorts = [
            80
            443
          ];
        })
        (lib.mkIf (locked != { }) {
          extraCommands = setup "iptables" "127.0.0.1" + setup "ip6tables" "::1";
          extraStopCommands = teardown "iptables" + teardown "ip6tables";
        })
      ];
  };
}
