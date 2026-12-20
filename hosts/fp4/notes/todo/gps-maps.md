# GPS + maps

Status: NMEA engine live with SV data, no fix yet (indoors);
geoclue2 + Marble staged, untested.

Update 2026-10-06 (adb shell): `mmcli -m 0
--location-enable-gps-nmea` streams `$PQWM1` (SV/CNo intact)
and `$PQWP2` stuck at `0.0` — classic cold start with no sky
and no SIM. `services.geoclue2.enable = true` + Marble
installed; MM needed a manual `systemctl start` after a
`switch` reactivation stopped it (note: switch doesn't restart
it). Watcher one-liner died on quoting; poll from the host.

Ground truth 2026-10-06 (read-only adb): `mmcli -m 0
--location-status` reports capabilities `3gpp-lac-ci,
gps-raw, gps-nmea, agps-msa, agps-msb`, signals `no` — expected
with no SIM, indoors, location never enabled. Upstream marks GPS Y (`reference/fairphone-fp4-
postmarketos-wiki.md`): "location works very well",
recipe `mmcli -m any --location-enable-gps-nmea`, go
outside, view in Gnome Maps. So step 1 below is proven
elsewhere — reproduce, don't invent.

Path, in order:

1. Prove a fix: outdoors (or by a window), `mmcli -m 0
   --location-enable-gps-raw` then poll `--location-status`
   / `--location-get`. With a SIM in, A-GPS help is possible.
2. Wire the fix to apps: `services.geoclue2` + a GPS source
   (`gpsd` is packaged; how the NMEA/raw stream reaches it
   from the QRTR modem is TBD — ModemManager location output
   may suffice directly).
3. Install a map app (all packaged, none installed):
   - `pkgs.kdePackages.marble` (26.08.1) — Qt/KDE, matches
     the shell, offline tiles possible.
   - `pkgs.pure-maps` — Qt, phone-first (Sailfish origin),
     offline-friendly; check Plasma fit.
   - `pkgs.gnome-maps` — GTK/Geoclue native, heaviest fit.

Note: online tiles work over wifi/mobile data as-is once
bearer 1 is up; offline packs matter for real navigation.

Next: SIM in, sky visible, step 1. Don't install map apps
until a fix is proven — a map with no position is wallpaper.
