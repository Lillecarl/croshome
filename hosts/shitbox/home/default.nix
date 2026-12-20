# shitbox's graphical session: domicile (./domicile.nix) and the user
# services beside it. ../contract.nix pins the service list, so a change
# here shows up in ../check-contract before it reaches the session.
{
  pkgs,
  ...
}:
{
  imports = [
    ../../../home/linux/gtk.nix
    ../../../home/linux/kitty.nix
    ./aid.nix
    ./cameractrls.nix
    ./cargo.nix
    ./domicile.nix
    ./remapper.nix
    ./vmagent.nix
  ];

  # gnome-keyring's agent (gcr-ssh-agent.socket) tells only systemd's user
  # environment where it listens, and a login shell starts before anything
  # imports it. Without this a shell has no agent, and a pymux server
  # started from one cannot link to dynhetz: its key has a passphrase.
  home.sessionVariables.SSH_AUTH_SOCK = "$XDG_RUNTIME_DIR/gcr/ssh";

  # dynhetz over wg-dynhetz, where no DNS names it. pymux's `connect
  # ssh://dynhetz` reads this file too (asyncssh).
  programs.ssh.settings.dynhetz.HostName = "10.100.0.1";

  home.packages = with pkgs; [
    firefox
    ddcutil
    wl-clipboard
    pavucontrol
  ];
}
