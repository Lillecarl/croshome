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

0. **wayland-protocols** (android_vendor_waydroid, base-patches-33/external/wayland-protocols):
   the build's `xdg-shell.xml` declares `xdg_wm_base` and `xdg_toplevel` version 3, without
   `suspended`, `configure_bounds` or `wm_capabilities`. Bump it to upstream's version 6. A
   client bound above its generated interface version gets events it cannot decode, and
   `hwc_wayland_thread` aborts on a failed dispatch. A second `xdg-shell.xml` inside hwcomposer
   would clash with `xdg_wm_base_interface` from the shared library, so the bump goes here.
1. **hwcomposer** (android_hardware_waydroid, on #95).
   - Bind `xdg_wm_base` at `min(advertised, 6)`. Fill every `xdg_toplevel_listener` slot
     (`configure_bounds`, `wm_capabilities` as no-ops): a NULL slot crashes on a v4+ compositor.
   - Keep `std::map<wl_surface*, bool> suspended` under #95's `refreshMutex`, not a walk over
     `display->windows` (that map is changed on two threads, and a new window's first configure
     runs before it is inserted). Insert in `window::create` before the roundtrip; parse
     `states` in the toplevel configure and latch it in `xdg_surface_handle_configure`
     (xdg-shell double-buffers states); erase in `~window`.
   - `hidden = at least one window, and every window suspended`. With no window at all there is
     no cap: a launch from the background would otherwise wait for a 1 Hz frame and a mode
     switch. A compositor without v6 never sends `suspended`, so it is never capped.
   - On a change of `hidden`, inside the same locked section as #95's `follow_refresh`, call
     `task1_1->setRefreshRateCap(hidden ? 1000 : 0)` and check `isOk()`. At start the composer
     sends 0 once: `hidden` starts false and changes only later, so a stale 1000 the task HAL
     kept from a dead composer would otherwise stand.
   - Append a 1000 mHz config in `hwc_open` right after #95's `if (rates.empty())
     rates.push_back(60000)`; earlier, it would defeat that fallback and start Android at 1 Hz.
     `output_handle_mode` ignores rates of 1000 mHz and below, so #95's monitor logic is
     unaffected. Apps see a 1 Hz mode in `Display.getSupportedModes()`.
   - The vsync thread puts the whole period in `tv_nsec`; a 1 s period reaches exactly 1e9 on a
     boundary and `nanosleep` fails with EINVAL in a loop. Split seconds and nanoseconds.
2. **task HAL** (same repo; ships in /system/bin/hw): `task@1.1` gains
   `oneway setRefreshRateCap(uint32_t millihertz)`, 0 = no cap. #95's thread carries the cap
   with its own `applied` value, which starts as "unknown" so the first 0 is sent. It calls
   IPlatform code 14 `setRefreshRateCap(float hz, IBinder token)` through a hand-written proxy,
   two-way so a missing method shows. `token` is one `BBinder` the HAL holds for its lifetime.
   - Old system image: the proxy gets `EX_TRANSACTION_FAILED` with `UNKNOWN_TRANSACTION`. On
     exactly that: log once, stop sending caps, keep #95's rate working. Any other failure keeps
     #95's retry.
   - system_server restart: `linkToDeath` on the platform binder clears `platform`, marks the
     cap unknown and wakes the thread, which replays it. (#95's loop only retries after a failed
     write, and it blocks while nothing changes.)
3. **lineage-sdk patch** (android_vendor_waydroid, base-patches-33/lineage-sdk/0007): append
   `void setRefreshRateCap(float hz, IBinder token)` to IPlatform. WayDroidService links to
   `token`'s death and clears the vote when the caller dies, then calls
   `DisplayManagerInternal.setRefreshRateCap(Display.DEFAULT_DISPLAY, hz)`. No uid check: the
   host's `waydroid session` reaches IPlatform as the desktop user's real uid (no user
   namespace), usually 1000, and IPlatform checks no caller for any method already.
4. **frameworks/base patch** (android_vendor_waydroid, base-patches-33/frameworks/base/0035):
   `DisplayModeDirector.PRIORITY_WAYDROID_IDLE`, the new `MAX_PRIORITY`, in
   `priorityToString`; `setRefreshRateCap(displayId, hz)` votes `forRefreshRates(0, hz)` on
   that display (not `GLOBAL_ID`, so virtual displays keep their rate) or clears it (`hz <= 0`).
   `DisplayManagerInternal` gains the abstract method; DMS `LocalService` forwards it. Votes are
   a SparseArray bounded by MIN/MAX, so a new top priority is safe. `LocalService` calls DMD
   without `mSyncRoot`, as `setShouldAlwaysRespectAppRequestedMode` does; DMD posts its change
   to a handler and never calls out under its `mLock`, so no new lock order.
   WayDroidService calls DMI under its own cap lock; nothing in DMS calls back into it.

Android 16 (`dev/lineage-23.2`) needs no frameworks/base patch. It has
`IDisplayManager.requestDisplayModes(token, displayId, modeIds)`: a vote at
`PRIORITY_SYSTEM_REQUESTED_MODES` (17, above the user settings) that links to `token`'s death.
WayDroidService runs in system_server, which holds `RESTRICT_DISPLAY_MODES`. It maps `hz` to the
ids of the modes at or below `hz`. base-patches-36 already bumps xdg-shell to version 7 (TheKit,
2026-12-09) and forces min = peak = highest rate (0015), which the cap outranks. Trap: a resize
hotplug renumbers modes (base-patches-36 0021), so WayDroidService must request again after one.

How the cap wins: #95's min=peak=rate gives a `[rate, inf]` vote at priority 3. With `[0, 1]`
on top the set is empty, so `DisplayModeDirector` drops priorities from the bottom until a mode
fits; from priority 4 up the 1 Hz mode fits. The base mode falls back to the first available
mode, 1 Hz, and the app-request range is capped too, so an app's frame-rate request cannot lift
it. It is the fallback loop that selects 1 Hz, not a vote that outranks the others.

The vote lives only in system_server memory and dies with its caller's token: a system_server
restart clears it (the HAL replays it), and a HAL death clears it. Nothing persists.

## What #95 could take from this

#95 writes `min_refresh_rate` and `peak_refresh_rate` and asks the maintainers about another
route. The same patch 4 with a second, lower priority (`[rate, rate]`) would follow the monitor
without touching Smooth display. That is an offer in the first post, not part of these patches.

## Faults and how they end

| fault | result |
| --- | --- |
| composer dies while capped | SurfaceFlinger dies with it and system_server restarts: vote gone. The task HAL may replay its 1000 to the new system_server; the new composer's 0 at start replaces it |
| task HAL dies while capped | WayDroidService sees the token die and clears the vote. #95 fetches the task service once, so later calls fail; the cap call checks `isOk()` and logs |
| system_server restarts | vote gone; the HAL's platform death link replays the latest cap |
| old system image (no code 14) | one log line, no cap, #95 unchanged |
| old vendor image (task@1.0 only) | `castFrom` gives null: no call |
| compositor without `suspended`, or no window | never capped |
| cap has no matching mode | `DisplayModeDirector` falls back to the default mode with a warning, ignoring min/peak until the next update |

## Tests

- fp4, driver + task HAL built from croshome's AOSP setup, laid over the images through
  `/var/lib/waydroid/overlay` (the task HAL is a system binary; the overlay covers /system too):
  prove the driver's hidden/shown transitions with a test-only task HAL build that maps the cap
  onto `peak_refresh_rate` (never shipped). Measure as in #76: under Home, front, way back.
- Check first that Domicile advertises `xdg_wm_base` v6 and sends `suspended` for a window under
  Home.
- Patches 3 and 4 cannot be built here (no system image build). State that in the PR; review
  them against lineage-20.0 sources line by line.
- Unknown: which compositors send `suspended` for a locked screen or another workspace.

### Results on fp4 (2027-01-02)

Driver of build 182 (octopus 68305ce5), task HAL from octopus-good 8b8df4fe with the test patch,
an overlay vendor manifest declaring task 1.1. Scripts and logs: solid-kubernetes `scratch/fs76`
(`run.sh`, `measure.py`, `wayback.sh`).

| case | all processes | GPU active | SurfaceFlinger |
| --- | --- | --- | --- |
| Home over Clock's stopwatch, no cap (stock) | 109 % | 100 % | 60 Hz |
| same, cap sent by the driver | 13.7 % | 9.1 % | 1.00 Hz |

- Home and a locked screen send `cap 1000`; recents keeps it (the card counts as suspended); a
  tap on the card sends `cap 0` 206–216 ms after the touch.
- Way back: SurfaceFlinger reports 60 Hz 3.5–4.6 s after the tap (3 runs, each poll ~0.35 s).
  The mode switch runs at the 1 s period of the old mode. The settings-only experiment gave
  0.9–1.9 s; a 10 Hz idle rate gives 0.27 s but keeps the GPU 87 % busy.
- #95 needs `task` 1.1 in android_device_waydroid's manifest: with 1.0 hwservicemanager refuses
  the 1.1 registration, the service falls back to 1.0, and the composer sends nothing.
- A HIDL stub must be built with Waydroid's libhwbinder patches: their `isHostHwBinder` virtual
  shifts `BHwBinder`'s vtable, and a stub built without it SEGVs on its first incoming call.
