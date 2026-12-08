# shitbox's graphical session: domicile (./domicile.nix) and the user
# services beside it. ../contract.nix pins the service list, so a change
# here shows up in ../check-contract before it reaches the session.
{
  config,
  pkgs,
  ...
}:
{
  imports = [
    ./aid.nix
    ./cameractrls.nix
    ./cargo.nix
    ./domicile.nix
    ./kitty.nix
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

  gtk = {
    enable = true;
    theme.name = "adw-gtk3-dark";
    theme.package = pkgs.adw-gtk3;
    gtk4.theme = config.gtk.theme;
    # For GTK3 apps that ask the setting rather than the theme name.
    gtk3.extraConfig.gtk-application-prefer-dark-theme = true;
  };

  # The one switch most apps read: xdg-desktop-portal reports it as
  # org.freedesktop.appearance color-scheme, which Firefox, Chromium,
  # Electron, libadwaita and Qt 6 follow. Unset, the portal says "no
  # preference" and they pick light.
  dconf.settings."org/gnome/desktop/interface".color-scheme = "prefer-dark";
  home.pointerCursor = {
    enable = true;
    name = "catppuccin-mocha-blue-cursors";
    package = pkgs.catppuccin-cursors.mochaBlue;
    gtk.enable = true;
  };
}
