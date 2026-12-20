# The desktop guest: one Wayland compositor that owns the MacBook's screen.
#
# ./default.nix adds the GPU module and one session, ./niri.nix or
# ./domicile.nix, which names its compositor in `macdesk.session`.
{
  config,
  lib,
  pkgs,
  ...
}:
{
  options.macdesk.session = lib.mkOption {
    type = lib.types.str;
    description = "The compositor command greetd logs lillecarl in to.";
  };

  config = {
    networking.hostName = "macdesk";

    users.users.lillecarl = {
      isNormalUser = true;
      uid = 1000;
      extraGroups = [
        "wheel"
        "video"
        "input"
      ];
      openssh.authorizedKeys.keys = [
        "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIF4AwtWUz3usygb2J6owsUJs4X2yTchIGZyI+VDE76tF"
      ];
    };
    security.sudo.wheelNeedsPassword = false;

    services.openssh = {
      enable = true;
      settings.PasswordAuthentication = false;
    };

    services.greetd = {
      enable = true;
      settings = rec {
        initial_session = {
          user = "lillecarl";
          command = "${pkgs.writeShellScript "macdesk-session" ''
            exec ${lib.getExe' pkgs.systemd "systemd-cat"} --identifier=macdesk ${config.macdesk.session}
          ''}";
        };
        default_session = initial_session;
      };
    };

    security.rtkit.enable = true;
    services.pipewire = {
      enable = true;
      alsa.enable = true;
      pulse.enable = true;
    };

    fonts.packages = [ pkgs.dejavu_fonts ];
    environment.systemPackages = [
      pkgs.adwaita-icon-theme # the cursor theme
      pkgs.firefox
      pkgs.foot
      pkgs.grim
      pkgs.mesa-demos
      pkgs.vulkan-tools
    ];

    virtualisation = {
      diskSize = 64 * 1024;
      writableStoreUseTmpfs = false;
      forwardPorts = [
        {
          from = "host";
          host.address = "127.0.0.1";
          host.port = 2226;
          guest.port = 22;
        }
      ];
      qemu.options = [
        "-audiodev coreaudio,id=snd"
        "-device virtio-sound-pci,audiodev=snd"
        # QEMU sends the pointer here, not to nixpkgs' usb-tablet, once the
        # guest's driver is up. Only this one scrolls finer than a wheel notch.
        "-device virtio-tablet-pci"
        # full-grab takes the Command chords macOS keeps for itself (Cmd+Tab,
        # Cmd+Space). It needs the Accessibility permission; without it QEMU
        # warns and carries on.
        "-display cocoa,gl=es,zoom-to-fit=on,full-screen=$MACDESK_FULLSCREEN,full-grab=$MACDESK_FULLSCREEN"
        "-qmp unix:$MACDESK_STATE/qmp.sock,server=on,wait=off"
      ];
    };
  };
}
