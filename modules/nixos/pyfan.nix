# pyfan: fan control from hwmon with a slow, heat-capacity-aware ramp
# (pkgs/pyfan). The settings are pyfan's JSON config, written from Nix.
{
  config,
  lib,
  pkgs,
  ...
}:

let
  cfg = config.services.pyfan;
  json = pkgs.formats.json { };
  pyfan = lib.getExe cfg.package;
in
{
  options.services.pyfan = {
    enable = lib.mkEnableOption "pyfan, the fan control service";

    package = lib.mkPackageOption pkgs "pyfan" { };

    settings = lib.mkOption {
      inherit (json) type;
      description = "pyfan's config: see pkgs/pyfan/src/pyfan/config.py.";
    };

    configFile = lib.mkOption {
      type = lib.types.path;
      readOnly = true;
      default = json.generate "pyfan.json" cfg.settings;
      defaultText = lib.literalMD "the settings as JSON";
      description = ''
        The generated config, also for a dry run by hand:
        `pyfan run --dry-run $(nix eval … services.pyfan.configFile)`.
      '';
    };
  };

  config = lib.mkIf cfg.enable {
    environment.systemPackages = [ cfg.package ];

    systemd.services.pyfan = {
      description = "Fan control";
      wantedBy = [ "multi-user.target" ];
      after = [ "systemd-modules-load.service" ];
      serviceConfig = {
        Type = "notify";
        NotifyAccess = "main";
        ExecStart = "${pyfan} --verbose run ${cfg.configFile}";
        # The chip keeps the last manual duty when the process dies; this
        # hands the fans back to the BIOS after any stop, crash or kill.
        ExecStopPost = "${pyfan} release ${cfg.configFile}";
        Restart = "always";
        RestartSec = 5;
        WatchdogSec = 30;
        RuntimeDirectory = "pyfan";
        RuntimeDirectoryPreserve = true;
      };
    };
  };
}
