# aid on shitbox, the same shape as dynhetz's (../../dynhetz/home.nix): the
# daemon runs ~/Code/aid's dev shell, the web UI and CLI come from the
# `aid` dev profile (`devprofile deploy aid`). Web UI: http://127.0.0.1:37815,
# login in ~/.local/state/aid-web/password.
#
# No environmentFile: dynhetz's holds its chat bot tokens and model keys, and
# a second poller on the same bot token would steal its updates. Sessions here
# use this machine's Claude Code login.
{
  config,
  inputs,
  osConfig,
  pkgs,
  ...
}:
{
  imports = [
    (inputs.aid.outPath + "/nix/home-manager.nix")
    ../../../modules/home/aid-dex.nix
  ];

  programs.devProfiles.profiles.aid = {
    package = pkgs.aid;
    units = [ "aid-web.service" ];
  };

  services.aid = {
    enable = true;
    package = config.programs.devProfiles.profiles.aid.shim;
    checkout = "${config.home.homeDirectory}/Code/aid";
    nixPackage = osConfig.nix.package;
    pymuxPackage = (import inputs.pyterm { inherit pkgs; }).pymux;
    extraPackages = [ pkgs.claude-agent-acp ];
    # Agents would otherwise inherit WAPTY_ID from whichever wrapped session
    # a restart runs under (../../../modules/home/wrapty.nix).
    environment.WRAPTY_DISABLE = "1";
    pluginsPath = [
      "${config.xdg.configHome}/aid/plugins"
      "${config.services.aid.checkout}/examples"
    ];
  };

  croshome.aidDex = {
    enable = true;
    email = "lillecarl@shitbox.local";
  };
}
