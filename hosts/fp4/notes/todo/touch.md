# Touch after kexec — facts, trials, elimination

## Hardware (fixed)
- Touch controller: Himax HX83112 (`himax_ts@48`) on GENI I2C `988000.i2c`
  (inside `geniqup@9c0000`), irq gpio 174, reset gpio 173 (gpiochip4
  lines 22/21; reset idles OUTPUT-high).
- This SE has the FIFO interface fused off (`GENI_IF_DISABLE_RO` reads
  FIFO_IF_DISABLE) → GPI DMA is the only transfer path. No FIFO fallback.
- SMMU is clean post-kexec (`preserved 0 boot mappings`, zero fault prints).
- SE firmware load is SKIPPED post-kexec (protocol reads valid → retained FW).

## Facts
1. Stage-0 (boot.img kernel) probes touch FINE every boot
   (`/nix/var/log/stage-0-pre-kexec.log`: `input: himax-touchscreen`,
   input2, irq 174 enabled). POR-state HW works with the old kernel.
2. Stage-2 post-kexec boot probe (t≈0.41s) ALWAYS fails: 3×
   `gpi ... Error in Transaction` → `DMA txn failed:3` (ABORTED) →
   `GPI transfer failed: -5` → `chip detect failed!`. No SMMU faults,
   no GENI overrun/illegal-cmd prints, no NACK prints.
3. `kexec -e` never runs driver `.shutdown` → 0002 (GPI quiesce on
   shutdown) is dead code on this path. Teardown must live in Ruby
   pre-kexec code (runs: remoteproc offline) or in new-kernel bring-up.
4. UNBIND IS POISON: unbinding the GENI adapter frees static DT pinctrl
   maps (UAF, Oops, slab corruption). Never unbind any device with
   `pinctrl-0`. Binding an unbound I2C *client* is safe (no unbind path).
5. Stage-2 runs the patched kernel (sha256 of `/run/current-system/kernel`
   matches local `fc88zh3.../Image.gz` which contains the patch strings).
6. gpio tooling (`libgpiod`) is in systemPackages and live on-device.

## Trials and verdicts
- T1 manual `bind 4-0048` at t≈200s: chip-detect PASSED (input6
  registered, IRQ enabled), later failed with `i2c communication error`
  at the FW/config stage. → NOT a hard wedge; some transfers succeed.
  Boot-time failure is timing/state-dependent, not absolute.
- T2 `gpioset` reset pulse (line 21 low 200ms) + bind: failed again.
  Procfs leak (`/proc/himax_touch` from T1 never cleaned up) makes every
  later bind fail at `proc_mkdir` (benign WARN trace) until reboot.
  → rebind tests need a fresh boot each round.
- T3 v4 kernel patch (0003: STOP+RESET retained GPI channels/EV at
  bring-up, conditional on non-default CHSTATE): built, pushed,
  hash-verified running. Zero `retains state` prints in dmesg.
  → ELIMINATED: GPI EV/CH channels read POR-default at stage-2
  bring-up. The wedge is NOT retained GPI channel state (XBL resets the
  block on warm reboot, and/or stage-0 runtime-PM deallocated them).
- T4 FIFO-mode fallback: ELIMINATED (HW fuse, see above).
- T5 `himax asleep` theory: WEAKENED — every probe pulses reset via
  `himax_gpio_power_config` before chip-detect.
- T6 sticky counter FOUND (dyndbg bind trace): dozens of transfers all
  `Transaction Success`, chip found, input6 registered — then
  `fp_read_i2c_status()` returns the module-global `i2c_error_count`
  left over from the FAILED BOOT probe (set once, never cleared).
  Probe fails with error 3 despite zero fresh failures. The bind
  failures were an artifact; the bus is healthy late.
  Fix: 0004 resets the counter on each probe entry; `himax-bind.service`
  binds 4-0048 late at every boot.
- T7 VERIFIED ON DEVICE: late bind succeeds fully (chip found, input6
  registered, zero fresh errors), user confirms touch works in Plasma.
  Touch is FUNCTIONAL. Remaining wart: the 0.41s boot probe still
  aborts (H0) and relies on the late-bind service.
- T8 (H0 narrowed, all on-device): failing and succeeding transfers
  use IDENTICAL TREs (only the result buffer differs) — wedge is 100%
  chip-side. NACK proven: i2cget to empty addr 0x30 yields event
  type:22 with identical words to the boot failure. ELIMINATED: 0006
  (+100ms settle, no change), 0007 (1.1s retry loop, still fails;
  hammering 30 transfers may wedge the chip further — reverted).
  Theory: reset released before rails ramp on cold boot (chip ready in
  time); across kexec rails never drop (chip still rebooting at first
  transfer). NEXT: map the bind-success threshold (bind at
  5/10/15/20s in one boot) to find what un-wedges it.

- T9 (2026-10-10) `988000.i2c/power/control=on` from boot: late bind
  still succeeds. ELIMINATED: runtime suspend/resume as the un-wedger.
- T10 the probe delay (0008) never ran in parallel with boot: himax is
  built in and probes synchronously in kernel init (`Run /init` came at
  46.97s with a 45s delay). Every delay trial froze the whole boot, the
  panel included. A 600s delay made the phone look dead (no USB, dark).
  All "time" eliminations above are void for this reason.
- T11 driver blacklisted (`initcall_blacklist=himax_common_init`),
  userspace `i2ctransfer` at 33s: the untouched chip ACKs every read,
  also with a driver-like 2ms reset pulse and an immediate read.
- T12 order in every boot: `chip detect failed` comes before
  `Initialized msm` and the `hx83112a` panel probe. Every successful
  probe ran after the panel came up.

## Root cause
The HX83112A is a TDDI (display and touch in one chip). Its touch side
NACKs until the DSI panel driver has initialised the chip. The himax
driver is built in and probes at 0.4s, before msm (0.70s) and the panel
(1.93s). Stage-0 never hits this because ABL leaves the panel running.

Fix: kernel 0006 returns -EPROBE_DEFER when chip detect fails, so the
driver core retries after later binds. `himax-bind.service`, the udev
no-suspend rule and 0008 are removed.

## Next steps
1. Verify 0006 on device: touch registers at boot with no late bind.
2. If a retry still lands too early, link the probe to the panel
   (DT `panel` phandle + drm_panel_follower) instead of plain defer.
