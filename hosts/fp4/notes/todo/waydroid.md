# Waydroid support

Status: WORKING with GAPPS, fully automated, 2026-10-07.

- `virtualisation.waydroid.enable` (NixOS module: binderfs
  assert passed, kernel already had binder/binderfs/PSI).
- `waydroid-init.service`: one-shot `waydroid init -s GAPPS
  -f` after network-online; downloaded lineage-20
  (Android 13) system 1.3GB + MAINLINE vendor over wifi
  (~40min at 0.5MB/s; Mac pipe to SourceForge was worse).
- `waydroid-session.service` (user unit, binds
  graphical-session, WAYLAND_DISPLAY=wayland-0).
- Verified: container RUNNING, session RUNNING,
  `sys.boot_completed=1`, IP 192.168.240.112, 33
  google/gms/vending packages, `show-full-ui` exits 0.
  Container internet verified (ping 9.9.9.9 + DNS resolve
  both work). Note: restarting the ADSP while the container
  runs wedges its veth; a container restart fixes it.

Note: Play Store still needs device registration (GSF ID)
before signing in — manual step on first use.

Waydroid needs binder + ashmem in the kernel and an Android system
image alongside the NixOS rootfs. Revisit after the hardware basics
are done.
