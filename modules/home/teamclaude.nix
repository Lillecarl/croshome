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
  ...
}:
{
  imports = [ (inputs.teamclaude.outPath + "/nix/home-manager-module.nix") ];

  config = lib.mkIf config.services.teamclaude.enable {
    services.teamclaude = {
      host = lib.mkDefault "127.0.0.1";
      # Upstream sets WorkingDirectory to a folder its ExecStartPre creates, but
      # systemd enters it before ExecStartPre runs: 200/CHDIR on a fresh home.
      # The "-" lets the first start run in $HOME instead.
      serviceConfig.WorkingDirectory = "-${config.xdg.stateHome}/teamclaude";
    };
  };
}
