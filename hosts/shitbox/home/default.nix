# shitbox's graphical session, ported from ~/Code/nixos users/lillecarl/gui.
# niri plus the user services it starts. ../contract.nix pins the generated
# config.kdl and the service list, so a change here shows up in
# ../check-contract before it reaches the session.
{
  config,
  lib,
  pkgs,
  ...
}:
{
  imports = [
    ./avizo.nix
    ./cameractrls.nix
    ./cliphist.nix
    ./domicile.nix
    ./kitty.nix
    ./niri.nix
    ./remapper.nix
    ./rofi.nix
    ./swaybg.nix
    ./swayidlelock.nix
    ./swaync.nix
    ./waybar.nix
  ];

  # Log in on tty1 and the session starts: the login environment goes to a
  # file niri.service reads (below), then systemctl waits on the unit and the
  # login ends when niri exits. `exec`, as fish goes on to a prompt after
  # `exit` in config.fish.
  programs.fish.loginShellInit = ''
    if test "$XDG_VTNR" = 1
      systemctl --user stop graphical-session.target
      env | string match --invert --regex '^SHLVL=' >$XDG_RUNTIME_DIR/nirienv
      exec systemctl --user --wait start niri
    end
  '';
  xdg.configFile."systemd/user/niri.service.d/override.conf".text = ''
    [Service]
    EnvironmentFile=%t/nirienv
  '';

  # gnome-keyring's agent (gcr-ssh-agent.socket) tells only systemd's user
  # environment where it listens, and the login shell above starts before
  # niri imports anything. Without this no shell under niri has an agent,
  # and a pymux server started from one cannot link to dynhetz: its key
  # has a passphrase.
  home.sessionVariables.SSH_AUTH_SOCK = "$XDG_RUNTIME_DIR/gcr/ssh";

  # dynhetz over wg-dynhetz, where no DNS names it. pymux's `connect
  # ssh://dynhetz` reads this file too (asyncssh).
  programs.ssh.settings.dynhetz.HostName = "10.100.0.1";

  home.packages = with pkgs; [
    firefox
    ddcutil # niri switches the right monitor's input at startup
    wl-clipboard
    pulsemixer # waybar's volume click
    pavucontrol
    swaynotificationcenter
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
