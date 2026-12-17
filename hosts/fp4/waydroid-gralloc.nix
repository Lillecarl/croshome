# gralloc: ../../default.nix's fp4-minigbm.vendor. dynhetz builds it (pynixd's
# containerfile plugin); copy it here before building this host:
# `pynix copy --from ssh-ng://dynhetz <path>`.
{ gralloc }:
{ pkgs, ... }:

let
  overlay = "/var/lib/waydroid/overlay/vendor";
in
{
  # Android's camera preview is YV12, and the vendor image's gralloc gives
  # EGL one plane of three: SurfaceFlinger draws it black. This gralloc has
  # waydroid/android_external_minigbm#4. Waydroid's overlay lays it over the
  # image's /vendor; a copy, as the container cannot see /nix/store.
  systemd.services.waydroid-gralloc = {
    description = "Lay Waydroid's patched minigbm gralloc over its vendor image";
    before = [ "waydroid-container.service" ];
    requiredBy = [ "waydroid-container.service" ];
    path = [
      pkgs.coreutils
      pkgs.findutils
    ];
    serviceConfig.Type = "oneshot";
    script = ''
      cd ${gralloc}
      find . -type f | while read -r file; do
        mode=644
        case "$file" in ./bin/*) mode=755 ;; esac
        install -Dm"$mode" "$file" "${overlay}/$file"
      done
    '';
  };
}
