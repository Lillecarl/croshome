{ pkgs, ... }:

let
  # The shell sets waydroid.font_scale at each session start and on each
  # change of the text size (domicile-svelte mobile/shell/src/android.ts).
  # Both conditions in one trigger: it fires when either changes and both
  # hold, so a value set while Android boots lands once boot completes.
  # exec_background: settings waits on system_server, and a plain exec
  # would hold init meanwhile. The shell user, as adb's `settings` runs:
  # as system, SettingsProvider finds no calling package and throws.
  rc = pkgs.writeText "domicile-font-scale.rc" ''
    on property:sys.boot_completed=1 && property:waydroid.font_scale=*
        exec_background - shell shell -- /system/bin/cmd settings put system font_scale ''${waydroid.font_scale}
  '';
in
{
  systemd.services.waydroid-container.restartTriggers = [ rc ];

  # Android apps follow Domicile's text size (domicile-svelte#174).
  # A copy, as the container cannot see /nix/store.
  systemd.services.waydroid-font-scale = {
    description = "Give Waydroid Domicile's text size";
    before = [ "waydroid-container.service" ];
    requiredBy = [ "waydroid-container.service" ];
    serviceConfig.Type = "oneshot";
    script = ''
      install -Dm644 ${rc} /var/lib/waydroid/overlay/vendor/etc/init/domicile-font-scale.rc
    '';
  };
}
