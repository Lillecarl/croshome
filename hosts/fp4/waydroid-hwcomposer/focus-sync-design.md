# Focus sync between Android and Domicile: design

Issue: Lillecarl/croshome#77. Status: design, no code.

Goal: Android's focused task follows Domicile's keyboard focus. When Android brings an open task
to front on its own, Domicile raises that task's window. Invariant: with the keyboard on a window
of task K, Android's focused task is K. Android sends a touch to its top window, so a wrong front
task takes the touches. (Assumed: all task windows fill the phone screen.)

## Decision (User, 2027-01-01): Domicile follows Android

History: the phone shell grants a focus request only for the shown window (`single.ts:321`,
commit 15aad02), so a request for a hidden window always failed. User chose to change the shell.

- No compositor change. The phone shell (waydroid session) gates the raise from `windows.list`:
  on a `focusrequest` for a hidden window, `single.ts` calls `show` only when no Home or Recents
  covers the windows, the last focus report names the shown window, that window has the same
  `pid` as the asker, and no focus ask of the shell is unanswered. Other requests keep 15aad02.
- Shell owner, proven in their VM: with Home or Recents up, the shell ignores a raise. The
  keyboard is then on the shell, so the driver sends none (`keyboard_task` = -1).
- Shell owner, proven in their VM: while a shell switch waits for its focus report, the shell
  ignores a raise and never replays it. The driver's refusal deadline covers this: it restores
  Android's focus to `keyboard_task`.
- All Android windows are one process: `domicile list-windows` gives pid 717764 for Contacts and
  Clock (build 144). The driver makes one Wayland connection (`wayland-hwc.cpp:2143`).
- The desktop shell calls `focusNewWindows` (`Desktop.svelte:100`), which grants any non-agent
  asker (`focus.ts:71-76`). The phone shell does not.

References: driver `~/Code/android_hardware_waydroid` 78dcb14 (5af0c114 plus
`window-queue.patch`; `text-input.patch` moves `wayland-hwc.*` lines by 2 to 7). Domicile
f5e48f02aa (`platform/core/compositor/src/`). Phone shell domicile-svelte 82dc1f9.

## Mode on fp4: single-window (inferred)

Measured (build 145): `dumpsys SurfaceFlinger` "HWC layers", with Play in front and Contacts and
Clock open behind, lists exactly one layer, `TID:184#com.android.vending/...`. Hidden full-screen
tasks send no layers; no status or navigation bar layer. The hidden tasks' Domicile windows stay.
So the front task is the topmost TID layer.

That fits only single-window mode. Multi-window `cleanup_stale_windows` erases every window
without a handled layer (`multi-window.cpp:76-89`), so Contacts and Clock would close.
Single-window cleanup (`single-window.cpp:52-100`) erases only `"Waydroid"`, keeps the other
windows, and draws a snapshot into each (`snapshot_inactive_app_window`, `wayland-hwc.cpp:94-121`).
Nothing in croshome sets `persist.waydroid.multi_windows`; it defaults to false
(`hwcomposer.cpp:768`). In this mode the driver draws a frame into one window: the first TID
layer from the bottom (`single-window.cpp:54-64`). Test 0 confirms the mode.

## Front task from the layers

`select_mode` makes a new mode in each `hwc_prepare` (`hwcomposer.cpp:198`), so focus state lives
in `struct display`. `layer_infos` is private (`multi-window.h:31`) or protected
(`single-window.h:32`). Add a virtual `int front_task() const` to `waydroid_mode` (default -1):
each mode walks its `layer_infos` from the top down and returns the first `LayerSplitType::TID`
(HWC1 sorts `hwLayers` back to front: from the contract, not checked in this tree).
`setup` names every layer, skip-flagged ones too (`waydroid_mode.cpp:119-133`), so a
`HWC_SKIP_LAYER` layer counts for z-order. `RawName` layers (`InputMethod`) do not count.

`hwc_set` calls it after the layer loop, with `windowsMutex` held (`hwcomposer.cpp:455-474`), and
notes whether that task has a window (`windows.find`). It stores both under `focusMutex`, signals
the worker and returns: no Wayland request, no binder call. No TID layer: keep the last front.

## State and locks

New fields in `struct display` (`wayland-hwc.h:302`) under a new `focusMutex`: `keyboard_task`
(-1 = not on Android), `keyboard_serial`, `enter_seq`, `front_task`, `front_has_window`, `armed`,
`expected` (task, deadline, retried), `pending` (target, enter_seq, deadline), `asked` (targets
asked in this `enter_seq`). Task ids, never window pointers: `hwc_set` erases windows.

Lock order: `windowsMutex`, then `focusMutex` (`windowsMutex` is recursive, `wayland-hwc.h:347`).
No thread takes `windowsMutex` while it holds `focusMutex`. **No binder call of the new code runs
under either lock**: the worker copies what it needs, unlocks, then calls. Three threads read
`display->task`: `window::create` (`getAppName`, `wayland-hwc.cpp:550-552`, already under
`windowsMutex` in `hwc_set`; it stays), the close handler (`:242-251`) and the worker. Each copies
the `sp` under `focusMutex`. `keyboard_serial` replaces the unguarded `keyboard_enter_serial`
(`wayland-hwc.h:354`): the Wayland thread writes it and the worker reads it.

## Trigger rule

One worker thread is the only caller of `setFocusedTask`. It waits on a condition variable with
the nearest deadline. The Wayland thread blocks in `wl_display_dispatch` (`wayland-hwc.cpp:2098`)
and cannot hold a timer; `hwc_set` must not block.

Events (Wayland thread and `hwc_set`; each only updates state and signals the worker):

- `keyboard_handle_enter` (`wayland-hwc.cpp:831`) on task K: `keyboard_task` = K,
  `keyboard_serial` = serial, `enter_seq`++, clear `asked` and `pending`, `armed` = false.
  If the stable front is K: `armed` = true, no call. Else `expected` = (K, now + E) and the worker
  calls `setFocusedTask(K)`. This replaces the direct call at `:861-862`, which calls on every
  enter. The skip is deliberate: it saves a binder call after a granted raise.
- Enter on a task-less window (task `"none"`, the multi-window `InputMethod` toplevel, or `"0"`):
  keep `keyboard_task` and `armed`; clear `pending`. It is not "elsewhere".
- `keyboard_handle_leave` (`:866`): `keyboard_task` = -1, `armed` = false, clear `pending`
  and `expected`.
- A window is destroyed (`window::~window`, `wayland-hwc.cpp:437`; callers are
  `cleanup_stale_windows`, `clear_open_windows` and `xdg_toplevel_handle_close`, all under
  `windowsMutex`): if its task is `keyboard_task`, set -1 and clear `pending` and `expected`.
  The driver never restores to a task that has no window. Limit: see "finished task" below.

The worker judges when the front has held one value for the settle time S (100 ms draft), and
again at each event and deadline. A front change restarts S, so a change is acted on once (edge).
The judgement compares levels, which recovers a missed edge (A to B to A inside S). Stable front F:

1. `keyboard_task` is -1: send the request for F once (budget per target and enter), start no
   refusal deadline (see the decision below). No token is possible before the first enter.
2. F is `keyboard_task`: `armed` = true; clear `expected`.
3. `expected` is set and its deadline has not passed: wait.
4. `expected` deadline passed and F is not the expected task: if not `retried`, call
   `setFocusedTask` again, set `retried` and a new deadline (now + E). Else log once and clear
   `expected`. Never loop.
5. `armed` is false: do nothing. This covers a Recents switch: keyboard B, front still A.
6. F has no window, or its window is new since the previous post: no request (edge cases).
7. F is in `asked` (refused in this enter): the first time, restore with `setFocusedTask(K)` and
   `expected`; after that, log only. So per target and enter: one request, at most two restores.
8. Otherwise send an activation request for F and add F to `asked`. A cap of 4 requests per
   second defers the rest: the worker judges again when the budget frees, so the final front
   is always judged.

E (expected deadline) is 300 ms draft. Measure S, E and D on the phone before they are fixed.

## Activation request

Protocol `xdg-activation-v1`. Preferred: a second patch on `external/wayland-protocols`, which
`default.nix:61-64` already patches (fractional scale); `waydroidPatched` (`:26-38`) must take a
list. Fallback: the XML in `hwcomposer/` with two genrules, as for `wayland-android.xml`
(`Android.bp:79-94`). Bind it in `registry_handle_global` (`wayland-hwc.cpp:1926`).

1. The worker copies F, `keyboard_serial` and `enter_seq`, and drops `focusMutex`. It takes
   `windowsMutex`, finds F's window by key, and sends `get_activation_token`,
   `set_serial(keyboard_serial, seat)`, `set_surface`, `commit`, then flushes. It makes no binder
   call here. `pending` = (F, `enter_seq`, no deadline yet).
2. The token's `done` comes on the Wayland thread. The listener takes `windowsMutex`, then
   `focusMutex`. If `pending` does not name F with the same `enter_seq`, or F's window is gone, it
   drops the token. Else it calls `activate(token, surface)` and sets the pending deadline to
   now + D (500 ms draft). The deadline starts at `activate`, not at the token request.

The serial is required: `earned` drops a token without one (`activation.rs:99-105`). With it,
Domicile grants when the asker holds the keyboard (`xdg_shell.rs:378-384`) and broadcasts
`focus_requested` (`:415`, `chrome_hub.rs:367`); the shell then applies its gate.

## Refusal

Nothing reports a refusal. The shell answers in another process, so `wl_display_sync` does not
bound it. Success is a `wl_keyboard.enter` on F, which clears `pending`. At the pending deadline
without that enter: clear `pending`. If `keyboard_task` is -1, do nothing more. Else call
`setFocusedTask(keyboard_task)` and set `expected`. F stays in `asked`, so the driver asks for F
no more until the next enter. This stops ping-pong with the shell. It also covers a raise that
the shell drops during its own switch (see the decision).

A late `done` after an enter finds `pending` cleared and drops its token. Accepted race: an
`activate` already on the wire when a user switch completes.

## Binder calls and a dead service

- The driver gets `IWaydroidTask` once (`wayland-hwc.cpp:2170`). If the task HAL restarts, every
  call fails. The worker checks `Return::isOk()`. On failure it gets the service again once, with
  no lock held, stores the new `sp` under `focusMutex`, and retries once. Then it logs.
- The task HAL caches `mActivityTaskManager` forever (`WaydroidTask.cpp:30-39`). It ignores the
  binder status and returns `Void()`. After a system_server restart every `setFocusedTask` fails
  silently, and `isOk()` stays true. The driver sees this only as missed `expected` deadlines
  (rule 4). The fix (reset the cache on a non-OK status and get the service again, for all three
  methods, or `linkToDeath`) belongs in `interfaces/task/1.0/default`. We do not build it:
  `default.nix:45` builds only `hwcomposer.waydroid`, and the service runs from `/system/bin/hw`
  (`vendor.waydroid.task@1.0-service.rc`). Open question 3.

## Edge cases and known limits

- Front with no window, case 1: launcher3 (Home and Android Recents). `is_blacklisted`
  (`hwcomposer.cpp:314`, list at `:739`) gives it no window. Single-window mode then closes every
  Android window (`single-window.cpp:57-60`), so `keyboard_task` becomes -1. The driver does
  nothing: there is nothing to raise, and Domicile shows its own Home.
- Front with no window, case 2: a translucent activity started with `FLAG_ACTIVITY_NEW_TASK` is
  its own task. In single-window mode its layer is above task A and is drawn into A's window. The
  driver does nothing: the user sees it in A's window, and a restore would hide it. In
  multi-window mode it gets its own full-screen window, and rule 8 applies.
- A new task: the shell shows the newest new window itself (`single.ts:230`, `:244-253`; not for
  `alreadyOpen`, `:211`). The driver sets only the pending deadline D; no enter by then runs the
  refusal path.
- A finished task keeps its window in single-window mode: cleanup erases only `"Waydroid"`
  (`single-window.cpp:68`), and a dead task sends no layers, like a hidden one. So `~window` does
  not fire, and `keyboard_task` can name a dead task. A refused raise then ends in one
  `setFocusedTask` plus one retry on that id (open question 5).
- A window the user closed: its key stays in `ignored_apps` (`wayland-hwc.cpp:260`) while the
  task has a layer (`single-window.cpp:84-97`; multi-window clears it each frame, `:91`).
- The front task is a guess from z-order: `IWaydroidTask.hal` has no getter and no callback.

## Decision: a front change while another app holds the keyboard

A non-Android window (a browser app) or the lock screen holds the keyboard, and Android fronts an
open task (an alarm, or a notification tap that Android routes).

**User, 2027-01-01: send the request anyway.** The token carries the driver's last
`keyboard_enter_serial`. Domicile refuses it, because the driver does not hold the keyboard, and
marks the window urgent (`xdg_shell.rs:397-401`). The per-target, per-enter budget still applies,
so one front change gives one mark. The refusal deadline does nothing, because `keyboard_task` is
-1. This replaces rule 1's "send nothing" for this case. Rejected: send nothing, because an
Android alarm or call screen would stay unseen.

Rejected: `setFocusedTask` on every touch-down. It fixes input but discards every switch Android
makes, so `waydroid app launch` of an open app shows the wrong app. One binder call per touch.

## Test plan on the phone

Logs: `logcat -b events -s wm_focused_root_task`, `dumpsys window | grep mCurrentFocus`, the driver
log, `dumpsys SurfaceFlinger` (HWC layers).

0. `getprop persist.waydroid.multi_windows` and `persist.waydroid.use_subsurface`. Expect
   single-window. If not, check the edge cases again for multi-window.
1. Repro: Recents, then Contacts. Then `domicile exec waydroid app launch com.android.deskclock`.
   Expected: Domicile shows Clock, and `mCurrentFocus` names deskclock. Needs the shell change.
   Without it: Contacts stays, and `mCurrentFocus` names Contacts after S + D.
2. Focus the Messages browser window, launch Clock from Android. Expected: Domicile keeps
   Messages, one request, and Clock gets an urgent mark. Then Contacts from Recents:
   `mCurrentFocus` is Contacts.
3. Home: `am start -c android.intent.category.HOME`. Expected: no request, no `setFocusedTask`.
   Record whether all Android windows close (single-window mode).
4. 20 Recents switches: each gives one `setFocusedTask` line (two with a logged retry) and no
   driver request.
5. After one `bringingFoundTaskToFront` line: at most one request and one `setFocusedTask` line.
6. Recents switch to B, with an Android start of A 50 ms after the tap. Expected: no request for
   A; B ends in front after at most one retry.
7. `input keyevent BACK` out of a shown app: no urgent mark. Launcher fronts: all windows close,
   no call. Another task fronts: one request; if refused, at most one call plus one retry.
8. Lock during a pending request, then unlock: no request or `setFocusedTask` while locked.
9. `setprop ctl.restart zygote`, then 5 Recents switches. Expected: `wm_focused_root_task` follows
   each switch. Today it will not (open question 3); the driver logs a missed `expected`.
10. `setFocusedTask` to a task id that is gone: at most one retry, then one log line.
11. IME shown in A, then start open app B from inside A: Domicile shows B with the keyboard.
12. Android fronts A and B 10 times a second for 5 s. Expected: at most 4 requests per second, and
    after it stops, Domicile's shown window and `mCurrentFocus` agree.

## Open questions

1. Confirm single-window mode on fp4 (test 0). The design is written for it.
2. Does `setFocusedTask` on the task already on top log a `wm_focused_root_task` line?
3. The task HAL fix (`WaydroidTask.cpp`) is not in our build. Options: send it upstream to
   Waydroid, or build `vendor.waydroid.task@1.0-service` here and put it in the system image.
4. Does every task change set `HWC_GEOMETRY_CHANGED`? If yes, skip the walk on other frames.
5. Does `setFocusedTask` on a dead task id fail safely (test 10)?
6. S (100 ms), E (300 ms) and D (500 ms): measure the shell's answer time on the phone.
7. The open decision for User above.
