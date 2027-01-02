# Android draws at 1 Hz while every window is hidden: design

Issue: Lillecarl/croshome#76. Status: design, no code.

Goal: while the Wayland compositor hides every Android window, Android runs at 1 Hz. When one
shows again, Android is back at the monitor's rate within about 1 s. Sound, calls and
notifications keep running. No user setting changes.

Measured on fp4 (#76 comments): under Home, all processes 109 % -> 14 % of a core, GPU active
100 % -> 9 %. 10 Hz keeps the GPU powered (autosuspend 66 ms < 100 ms frame gap), so 1 Hz.

## Facts the design rests on

- SurfaceFlinger paces apps from the active display mode's period. It never takes a vsync sample
  from this driver (`No Last HW vsync`), so the driver's vsync thread does not set the rate.
- Android switches seamlessly between two configs of the same size: a test driver with 60 and
  1 Hz configs got `setActiveConfig(1)` and a live window at 1 Hz, and `setActiveConfig(0)` after
  the cap was lifted. A hotplug that changes one config's period instead freezes the window.
- AOSP 13 has no system_server entry point that caps the refresh range. `DisplayModeDirector`
  votes are private; a top-priority `[0, cap]` vote beats the user's min/peak settings and an
  app's frame-rate request (lines 266-298, 324-392 of `DisplayModeDirector.java`).
- Waydroid already patches frameworks/base (base-patches-33, 34 patches) and lineage-sdk
  (`WayDroidService`, IPlatform codes 1-13; the host's `tools/interfaces/IPlatform.py` hardcodes
  them, so a new method is code 14).
- Base: waydroid/android_hardware_waydroid#95 (TechyAditya, open). It adds `task@1.1` with
  `setRefreshRate(mHz)`, one display config per monitor rate in a list that only grows, and a
  task HAL thread that waits for `waydroidplatform` and retries.

## Chain

1. **hwcomposer** (android_hardware_waydroid, on #95).
   - Bind `xdg_wm_base` at `min(advertised, 6)`. Parse `states` in the toplevel configure;
     keep `suspended` per window.
   - Append a 1000 mHz config to #95's list once, before SurfaceFlinger first reads the configs.
   - `hidden = no window, or every window suspended`. On a change: `task1_1->setRefreshRateCap(
     hidden ? 1000 : 0)`. At composer start: `setRefreshRateCap(0)`, so a cap left by a crashed
     composer clears.
   - A compositor without v6 never sends `suspended`: nothing changes. `wl_shell` likewise.
2. **task HAL** (same repo): `task@1.1` gains `oneway setRefreshRateCap(uint32_t millihertz)`,
   0 = no cap. #95's thread applies both values: it holds the latest cap and calls IPlatform code
   14 `setRefreshRateCap(float hz)` through a hand-written proxy. A system image without code 14
   answers `UNKNOWN_TRANSACTION`: log once, stop sending caps, keep #95's rate working.
   system_server restart: the thread's existing re-get-and-retry replays the cap.
3. **lineage-sdk patch** (android_vendor_waydroid, base-patches-33/lineage-sdk/0007): append
   `void setRefreshRateCap(float hz)` to IPlatform. WayDroidService accepts it only from
   `Process.SYSTEM_UID` (the task HAL runs as system; the host reaches IPlatform through
   gbinder and must not cap), then calls `DisplayManagerInternal.setRefreshRateCap(
   Display.DEFAULT_DISPLAY, hz)`.
4. **frameworks/base patch** (android_vendor_waydroid, base-patches-33/frameworks/base/0035):
   `DisplayModeDirector.PRIORITY_WAYDROID_IDLE`, the new `MAX_PRIORITY`, in
   `priorityToString`; `setRefreshRateCap(displayId, hz)` votes `forRefreshRates(0, hz)` or
   clears it (`hz <= 0`). `DisplayManagerInternal` gains the abstract method; DMS `LocalService`
   forwards it.

The vote lives only in system_server memory: a system_server restart clears it, and the task HAL
replays it. Nothing persists, so no crash leaves Android at 1 Hz after a reboot.

## What #95 could take from this

#95 writes `min_refresh_rate` and `peak_refresh_rate` and asks the maintainers about another
route. The same patch 4 with a second, lower priority (`[rate, rate]`) would follow the monitor
without touching Smooth display. That is an offer in the first post, not part of these patches.

## Faults and how they end

| fault | result |
| --- | --- |
| composer dies while capped | task HAL keeps the cap; the new composer sends 0 at start |
| task HAL dies while capped | the vote stays; the restarted HAL sends nothing until the composer calls again. Open: the composer re-sends its state when it re-gets the task service (#95 re-gets it on death?) |
| system_server restarts | vote gone; the HAL's retry loop replays the latest cap |
| old system image (no code 14) | one log line, no cap, #95 unchanged |
| compositor without `suspended` | never capped |
| cap has no matching mode | `DisplayModeDirector` falls back to the default mode with a warning |

## Tests

- fp4, driver + task HAL built from croshome's AOSP setup, system image unchanged: prove the
  driver's hidden/shown transitions with a test-only task HAL that maps the cap onto
  `peak_refresh_rate` (never shipped). Measure as in #76: under Home, front, way back.
- Patches 3 and 4 cannot be built here (no system image build). State that in the PR; review
  them against lineage-20.0 sources line by line.
- Unknown: which compositors send `suspended` for a locked screen or another workspace.
