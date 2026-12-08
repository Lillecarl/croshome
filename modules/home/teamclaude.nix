# TeamClaude on loopback :3456, upstream's module plus local fixes. A host
# sets `services.teamclaude.enable`. The `claude` fish function sends model
# requests through the proxy when it answers, else directly.
# The accounts live in the mutable ~/.config/teamclaude.json, which the
# proxy rewrites on every token refresh; `teamclaude import` and `teamclaude
# login` put them there. Only Claude Code may use the pooled subscriptions.
{
  config,
  inputs,
  lib,
  pkgs,
  ...
}:
let
  cfg = config.services.teamclaude;
  configFile =
    if cfg.configFile == null then "${config.xdg.configHome}/teamclaude.json" else cfg.configFile;
  stateDirectory =
    if cfg.stateDirectory == null then "${config.xdg.stateHome}/teamclaude" else cfg.stateDirectory;
  # Upstream's module is systemd only. On darwin the same server runs as a
  # launchd agent; upstream's systemd unit is inert there, since
  # systemd.user.enable defaults to Linux.
  darwinStart = pkgs.writeShellScript "teamclaude-launchd" ''
    set -eu
    ${pkgs.coreutils}/bin/install -d -m 0700 \
      "$(${pkgs.coreutils}/bin/dirname ${lib.escapeShellArg configFile})" \
      ${lib.escapeShellArg stateDirectory}
    cd ${lib.escapeShellArg stateDirectory}
    exec ${lib.getExe cfg.package} ${
      lib.escapeShellArgs (
        [
          "server"
          "--headless"
        ]
        ++ lib.optionals (cfg.logDirectory != null) [
          "--log-to"
          cfg.logDirectory
        ]
        ++ cfg.extraArgs
      )
    }
  '';
in
{
  imports = [ (inputs.teamclaude.outPath + "/nix/home-manager-module.nix") ];

  config = lib.mkIf cfg.enable (
    lib.mkMerge [
      {
        services.teamclaude = {
          host = lib.mkDefault "127.0.0.1";
          # Upstream sets WorkingDirectory to a folder its ExecStartPre creates, but
          # systemd enters it before ExecStartPre runs: 200/CHDIR on a fresh home.
          # The "-" lets the first start run in $HOME instead.
          serviceConfig.WorkingDirectory = "-${config.xdg.stateHome}/teamclaude";
        };
      }
      (lib.mkIf pkgs.stdenv.hostPlatform.isDarwin {
        launchd.agents.teamclaude = {
          enable = true;
          config = {
            ProgramArguments = [ "${darwinStart}" ];
            EnvironmentVariables = {
              TEAMCLAUDE_CONFIG = configFile;
              TEAMCLAUDE_DISABLE_AUTOUPDATE = "1";
            }
            // lib.optionalAttrs (cfg.host != null) { TEAMCLAUDE_HOST = cfg.host; }
            // cfg.environment;
            KeepAlive = true;
            RunAtLoad = true;
            ProcessType = "Interactive";
            # Not in stateDirectory: launchd opens these before the script creates it.
            StandardOutPath = "${config.home.homeDirectory}/Library/Logs/teamclaude.log";
            StandardErrorPath = "${config.home.homeDirectory}/Library/Logs/teamclaude.log";
          };
        };
      })
    ]
  );
}
