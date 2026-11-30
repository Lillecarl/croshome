{
  lib,
  pkgs,
  ...
}:
{
  # The C920 forgets its controls when it loses power. cameractrls-gtk4 tunes
  # them against a preview and saves presets in ~/.config/hu.irl.cameractrls;
  # cameractrlsd loads preset 1 on each camera as /dev/video* appears.
  home.packages = [ pkgs.cameractrls-gtk4 ];

  systemd.user.services.cameractrlsd = {
    Unit.Description = "Load each camera's saved cameractrls preset";
    Service = {
      ExecStart = lib.getExe' pkgs.cameractrls-gtk4 "cameractrlsd";
      Restart = "on-failure";
    };
    Install.WantedBy = [ "default.target" ];
  };
}
