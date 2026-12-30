# Android as the phone runs it: started by the first Android app, with the
# shell's navigation bar in place of its own.
{
  config,
  lib,
  pkgs,
  ...
}:
let
  waydroid = lib.getExe config.virtualisation.waydroid.package;
  applications = "/home/alice/.local/share/applications";

  properties = {
    "qemu.hw.mainkeys" = 1;
    "persist.waydroid.suspend" = false;
    # What hwcomposer sets for the desk's scale. A fast boot reads the density
    # before that, and draws everything at half the size.
    "ro.sf.lcd_density" = builtins.floor (config.testDesk.scale * 180);
  }
  # The 2D virtio-gpu has a render node too, where Waydroid's Mesa crashes
  # Android's compositor.
  // lib.optionalAttrs (!config.vivarium.display.gpu) {
    "ro.hardware.gralloc" = "default";
    "ro.hardware.egl" = "swiftshader";
  };
in
{
  vivarium.memory = "6144M";
  # What a named environment keeps: Android's apps, settings and data. Android
  # is ready 21 s after its session starts on them, and 36 s with none.
  vivarium.persist = [ "/home/alice/.local/share/waydroid" ];

  virtualisation.waydroid.package = pkgs.waydroid-nftables.overrideAttrs (old: {
    patches = (old.patches or [ ]) ++ [
      ../../hosts/fp4/patches/waydroid-wait-for-boot-before-launch.patch
    ];
  });

  systemd.services.waydroid-properties = {
    after = [ "waydroid-init.service" ];
    before = [ "waydroid-container.service" ];
    requiredBy = [ "waydroid-container.service" ];
    serviceConfig.Type = "oneshot";
    script = ''
      ${lib.concatLines (
        lib.mapAttrsToList (
          name: value:
          "${lib.getExe pkgs.crudini} --set /var/lib/waydroid/waydroid.cfg properties ${name} ${
            lib.generators.mkValueStringDefault { } value
          }"
        ) properties
      )}
      ${waydroid} upgrade --offline
    '';
  };

  systemd.user.services.waydroid-session.serviceConfig = {
    Type = "dbus";
    BusName = "id.waydro.Session";
  };
  services.dbus.packages = [
    (pkgs.writeTextDir "share/dbus-1/services/id.waydro.Session.service" ''
      [D-BUS Service]
      Name=id.waydro.Session
      Exec=${pkgs.coreutils}/bin/false
      SystemdService=waydroid-session.service
    '')
  ];

  # Waydroid writes an entry for each app once Android runs, and hides those of
  # Android's own apps. It keeps a `NoDisplay` that is there already.
  systemd.tmpfiles.settings.android-contacts =
    lib.genAttrs
      [
        "/home/alice/.local"
        "/home/alice/.local/share"
        applications
        "/home/alice/.local/share/waydroid"
      ]
      (_: {
        d = {
          user = "alice";
          group = "users";
        };
      })
    // {
      "${applications}/waydroid.com.android.contacts.desktop".C = {
        user = "alice";
        group = "users";
        mode = "0644";
        argument = "${pkgs.writeText "contacts.desktop" ''
          [Desktop Entry]
          Type=Application
          Name=Contacts
          Exec=waydroid app launch com.android.contacts
          Categories=X-WayDroid-App;
          NoDisplay=false
        ''}";
      };
    };
}
