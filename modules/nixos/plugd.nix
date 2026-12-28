# plugd: one async daemon for Python plugins (pkgs/plugd, croshome #26).
# Two instances: `system` as root on the system bus, `session` per user on
# the session bus. Each has its own venv of plugins.
{
  config,
  lib,
  pkgs,
  ...
}:

let
  cfg = config.services.plugd;
  json = pkgs.formats.json { };
  prefix = "dev.lillecarl.plugd";

  # fp4 evaluates with Mobile NixOS's nixpkgs, which has no croshome overlay.
  defaultPackage =
    pkgs.plugd or (pkgs.python314Packages.callPackage ../../pkgs/plugd {
      pythonVenv = pkgs.callPackage ../../pkgs/python-venv { };
      inherit (pkgs) jq;
    });

  instanceOptions = scope: {
    enable = lib.mkEnableOption "the ${scope} instance of plugd";

    plugins = lib.mkOption {
      type = lib.types.functionTo (lib.types.listOf lib.types.package);
      default = _: [ ];
      defaultText = lib.literalExpression "ps: [ ]";
      example = lib.literalExpression "ps: [ ps.nfc ]";
      description = "The plugins of this instance, picked from `plugd.plugins`.";
    };

    settings = lib.mkOption {
      inherit (json) type;
      default = { };
      example = {
        hello.greeting = "hej";
      };
      description = "Each plugin's settings, by plugin name: the fields of its `Config` class.";
    };

    disabled = lib.mkOption {
      type = lib.types.listOf lib.types.str;
      default = [ ];
      description = "Installed plugins this instance does not start.";
    };

    verbose = lib.mkOption {
      type = lib.types.ints.between 0 2;
      default = 0;
      description = "Log level in the journal: 0 warnings, 1 also info, 2 also debug.";
    };

    flushInterval = lib.mkOption {
      type = lib.types.ints.positive;
      default = 300;
      description = ''
        Seconds between the store's writes to flash. Each write wakes the CPU
        and the storage; a crash loses at most this much of the plugins' rows.
      '';
    };

    venv = lib.mkOption {
      type = lib.types.package;
      readOnly = true;
      default = cfg.package.withPlugins cfg.${scope}.plugins;
      defaultText = lib.literalMD "plugd with the chosen plugins";
      description = "The venv this instance runs.";
    };

    configFile = lib.mkOption {
      type = lib.types.path;
      readOnly = true;
      default = json.generate "plugd-${scope}.json" {
        inherit (cfg.${scope}) settings disabled;
        flush_interval = cfg.${scope}.flushInterval;
      };
      defaultText = lib.literalMD "the settings as JSON";
      description = "The generated configuration of this instance.";
    };
  };

  serviceConfig = scope: {
    Type = "notify";
    NotifyAccess = "main";
    ExecStart = lib.concatStringsSep " " (
      [
        (lib.getExe cfg.${scope}.venv)
        "--${scope}"
        "--config"
        "${cfg.${scope}.configFile}"
      ]
      ++ lib.genList (_: "-v") cfg.${scope}.verbose
    );
    Restart = "on-failure";
    RestartSec = 5;
    # The heartbeat stops when the event loop blocks: see plugd.watchdog.
    WatchdogSec = 30;
    StateDirectory = "plugd";
  };

  # One send_destination per bus name, read from the venv's own plugin list.
  # Not send_destination_prefix: dbus-broker does not know it, logs, and
  # keeps the rule as a bare <allow/>, which allows every send.
  busPolicy =
    pkgs.runCommand "plugd-bus-policy"
      { nativeBuildInputs = [ pkgs.jq ]; }
      ''
        ${lib.getExe cfg.system.venv} --system --config ${cfg.system.configFile} --list > plugins.json
        sends=$(jq -r '(["${prefix}"] + map(.bus_name))[] | "    <allow send_destination=\"\(.)\"/>"' plugins.json)
        mkdir -p $out/share/dbus-1/system.d
        cat > $out/share/dbus-1/system.d/${prefix}.conf <<EOF
        <!DOCTYPE busconfig PUBLIC "-//freedesktop//DTD D-Bus Bus Configuration 1.0//EN"
         "http://www.freedesktop.org/standards/dbus/1.0/busconfig.dtd">
        <busconfig>
          <policy user="root">
            <allow own_prefix="${prefix}"/>
        $sends
          </policy>
          <policy group="${cfg.system.clientGroup}">
        $sends
          </policy>
        </busconfig>
        EOF
      '';

  polkitActions = pkgs.writeTextDir "share/polkit-1/actions/${prefix}.policy" ''
    <?xml version="1.0" encoding="UTF-8"?>
    <!DOCTYPE policyconfig PUBLIC "-//freedesktop//DTD polkit Policy Configuration 1.0//EN"
     "http://www.freedesktop.org/software/polkit/policyconfig-1.dtd">
    <policyconfig>
      <action id="${prefix}.manage">
        <description>Start, stop and restart plugd plugins</description>
        <message>Authentication is required to manage plugd plugins</message>
        <defaults>
          <allow_any>no</allow_any>
          <allow_inactive>no</allow_inactive>
          <allow_active>auth_admin</allow_active>
        </defaults>
      </action>
    </policyconfig>
  '';
in
{
  options.services.plugd = {
    package = lib.mkOption {
      type = lib.types.package;
      default = defaultPackage;
      defaultText = lib.literalExpression "pkgs.plugd";
      description = "plugd without plugins; each instance adds its own.";
    };

    system = instanceOptions "system" // {
      clientGroup = lib.mkOption {
        type = lib.types.str;
        default = "wheel";
        description = ''
          The group whose members may call the system instance's plugins on
          the bus. Root may always.
        '';
      };

      manageGroup = lib.mkOption {
        type = lib.types.str;
        default = "wheel";
        description = ''
          The group polkit lets start, stop and restart system plugins with
          no password. The phone has no authentication agent to ask for one.
        '';
      };
    };

    session = instanceOptions "session";
  };

  config = lib.mkMerge [
    (lib.mkIf cfg.system.enable {
      services.dbus.packages = [ busPolicy ];
      environment.systemPackages = [ polkitActions ];
      security.polkit.enable = true;
      security.polkit.extraConfig = ''
        polkit.addRule(function(action, subject) {
          if (action.id == "${prefix}.manage" && subject.isInGroup("${cfg.system.manageGroup}")) {
            return polkit.Result.YES;
          }
        });
      '';

      systemd.services.plugd = {
        description = "plugd, the system instance";
        wantedBy = [ "multi-user.target" ];
        after = [ "dbus.service" ];
        requires = [ "dbus.service" ];
        serviceConfig = serviceConfig "system";
      };
    })

    (lib.mkIf cfg.session.enable {
      systemd.user.services.plugd = {
        description = "plugd, the session instance";
        wantedBy = [ "default.target" ];
        after = [ "dbus.socket" ];
        requires = [ "dbus.socket" ];
        serviceConfig = serviceConfig "session";
      };
    })
  ];
}
