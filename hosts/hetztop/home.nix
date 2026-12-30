# hetztop is an app server now; dynhetz is the workstation. So it does not
# import ../../home, the workstation's home with agents, editors' language
# servers, browsers and mail, which was 10.9 GB of this system's 19 GB.
# Like hosts/cros, it adds what a server shell needs by name.
{
  osConfig,
  pkgs,
  inputs,
  ...
}:
{
  imports = [
    # ../../home/fish.nix sets catppuccin options.
    inputs.catppuccin.homeModules.catppuccin
    ../../modules/home/user-secrets.nix
    ../../home/fish.nix
    ../../home/hcloud.nix
    ../../home/llm-api-key.nix
    ../../home/tmux.nix
    ../../home/vcs.nix
  ];

  # There is a NixOS underneath this one, so take its stateVersion rather than
  # keep a second copy that can drift from it.
  home.stateVersion = osConfig.system.stateVersion;

  programs.home-manager.enable = true;

  # Plain helix: no language servers on a server.
  programs.helix = {
    enable = true;
    defaultEditor = true;
  };

  home.packages = [
    pkgs.ripgrep
    pkgs.fd
    pkgs.jq
    pkgs.btop
  ];
}
