# cameraHal: ../../default.nix's fp4-camera-hal, an x86_64-linux build.
# Elsewhere, copy it from dynhetz before building this host:
# `pynix copy --from ssh-ng://dynhetz <path>`.
{ cameraHal }:
{ pkgs, ... }:

let
  overlay = "/var/lib/waydroid/overlay/vendor";
in
{
  # The copy below runs only when the container starts.
  systemd.services.waydroid-container.restartTriggers = [ cameraHal ];

  # The image's HAL calls every camera external; apps like BankID open only a
  # back camera. A copy, as the container cannot see /nix/store.
  systemd.services.waydroid-camera-hal = {
    description = "Lay the camera HAL that knows back from front over Waydroid's vendor image";
    before = [ "waydroid-container.service" ];
    requiredBy = [ "waydroid-container.service" ];
    path = [ pkgs.coreutils ];
    serviceConfig.Type = "oneshot";
    script = ''
      cd ${cameraHal}
      for file in lib/camera.device@3.4-external-impl.so etc/external_camera_config.xml; do
        install -Dm644 "$file" "${overlay}/$file"
      done
    '';
  };
}
