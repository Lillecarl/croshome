# What the desktop session needs from the system, beside ./domicile.nix.
{ ... }:
{
  # gnome-keyring holds the secrets domicile's portal hands it
  # (org.freedesktop.impl.portal.Secret) and runs the SSH agent at
  # $XDG_RUNTIME_DIR/gcr/ssh. Login unlocks it.
  services.gnome.gnome-keyring.enable = true;
  # domicile's module adds its portal and routing but does not turn
  # xdg-desktop-portal on.
  xdg.portal.enable = true;
  security.pam.services.login.enableGnomeKeyring = true;
  security.polkit.enable = true;
  # home-manager's dconf settings need it (./home/default.nix).
  programs.dconf.enable = true;
  hardware.graphics.enable = true;
  fonts.enableDefaultPackages = true;

  security.rtkit.enable = true;
  services.pipewire = {
    enable = true;
    alsa.enable = true;
    pulse.enable = true;
    wireplumber.enable = true;
  };

  hardware.bluetooth = {
    enable = true;
    powerOnBoot = true;
  };

  # Screen capture through domicile's ScreenCast portal, a test client for it.
  programs.obs-studio.enable = true;

  services.udisks2.enable = true; # the domicile shell's drives panel
  hardware.uinput.enable = true;
  services.avahi = {
    enable = true;
    nssmdns4 = true;
  };
}
