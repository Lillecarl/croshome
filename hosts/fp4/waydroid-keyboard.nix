# hwcomposer, keyboard: ../../default.nix's fp4-hwcomposer and fp4-keyboard,
# x86_64-linux builds. Elsewhere, copy them from dynhetz before building this
# host: `pynix copy --from ssh-ng://dynhetz <path>`.
{ hwcomposer, keyboard }:
{ pkgs, ... }:

let
  overlay = "/var/lib/waydroid/overlay";
in
{
  # The copy below runs only when the container starts.
  systemd.services.waydroid-container.restartTriggers = [
    hwcomposer
    keyboard
  ];

  # The phone shell's keyboard types into Android: hwcomposer reports Android's
  # text fields to it, and the app is an input method that draws nothing.
  # A copy, as the container cannot see /nix/store. The files stay in the
  # overlay when this unit is gone: delete them to get Android's keyboard back.
  systemd.services.waydroid-keyboard = {
    description = "Lay the host's keyboard and its hwcomposer over Waydroid's images";
    before = [ "waydroid-container.service" ];
    requiredBy = [ "waydroid-container.service" ];
    path = [ pkgs.coreutils ];
    serviceConfig.Type = "oneshot";
    script = ''
      for file in lib/hw/hwcomposer.waydroid.so lib64/hw/hwcomposer.waydroid.so \
          lib/vendor.waydroid.task@1.1.so lib64/vendor.waydroid.task@1.1.so; do
        install -Dm644 "${hwcomposer}/$file" "${overlay}/vendor/$file"
      done
      file=app/HostKeyboard/HostKeyboard.apk
      install -Dm644 "${keyboard}/$file" "${overlay}/system/$file"
      install -Dm644 -t "${overlay}/vendor/overlay" "${keyboard}/overlay/HostKeyboardOverlay.apk"
    '';
  };
}
