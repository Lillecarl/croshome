# Untethered kernel iteration via kexec

Scope (decided 2026-10-11): kexec is only for booting. Stage-0 kexecs
into the selected generation; that is the only supported jump. A new
kernel arrives by `switch` (or `nix-env --set`) and a reboot. Kexec
from a running system is out of scope: it loses USB (QMP PHY re-init
timeout), leaves stray QUP DMA, and its last test went dark. The
`kexec-into-generation` helper is removed. Do not reintroduce it.

Next (user request 2026-10-11): try kexec-hardboot, document and test
it as a candidate to upstream to Mobile NixOS. Users want the kernel
from their generation; hardboot gives it hardware state as the
bootloader leaves it, not as stage-0 leaves it. Idea
(https://xdaforums.com/t/dev-patch-kexec-hardboot.2833934/): stage-0
writes the next kernel, initrd and DTB to a reserved RAM region with a
magic, does a warm reboot, and an early hook in the boot.img kernel
jumps to the stored kernel. First test: does a reserved region of
about 70 MB survive ABL/XBL across a warm reboot? Ramoops proves a
small one does. Would make 0003 (GPI), 0005 (rmtfs) and 0015 (kexec
DTB) unnecessary.

Prior art: the Nexus 7 (Tegra 3, ARM32) patch, mirrored at
build.sailfishos.org nemo:devel:hw:nv:tegra3:nexus7. It adds a
KEXEC_HARDBOOT flag; relocate_kernel.S writes {magic 0x4a5db007, entry,
mach type, atags} to a fixed page and resets; the zImage decompressor
head.S checks the page, clears the magic, and jumps. On arm64 ABL
unpacks the Image itself, so the check belongs in
arch/arm64/kernel/head.S primary_entry (MMU and caches off), with x0 =
the stored DTB. Retention test plan: a no-map reserved-memory node at a
fixed address, a pattern written through /dev/mem (DEVMEM=y; no-map
regions are not System RAM, so STRICT_DEVMEM allows them), warm
reboot, compare.

Status: WIRED. Stage-0 kexec from the recovery menu works on the
FP4, tested 2026-10-07 (boot.img with stage-0 initrd -> auto-kexec
after the 15s menu -> generation stage-1 -> stage-2, adb back in
~60s, `mobile-nixos.kexec=yes` + 19 forwarded androidboot params
in cmdline).

Upstream-shape (mobile-nixos): android boot.img carries the stage-0
initrd (no-op when stage-0 unsupported, same as u-boot); dtb-mapping
generated from appendDTB; forwardCmdline bootConfig; Ruby forwards
matches minus init/mobile-nixos.*/skip_initramfs; FP4 sets
supportsStage-0. Docs in boot_process.adoc.

Flashed: stage-0 boot.img is on `boot_b` (2026-10-07), plain
`reboot` now boots the menu -> kexec -> Plasma with no host
involved. Untethered kernel iteration is live: push a generation,
reboot, the new kernel is picked up.

Kexec bugs found 2026-10-07 (direct `fastboot boot` is healthy,
kexec'd boots are not — proven by A/B test):

- Touch dead after kexec: GPI DMA controller (900000.dma) wedged,
  `EV ALLOCATE completion timeout` persists across driver
  unbind/bind (HW-level stuck; re-BIND even hangs) -> geni_i2c
  988000 probe fails -> no himax device. Remote sysfs recovery
  impossible. ROOT CAUSE, refined 2026-10-08: v1 .shutdown only
  reset ch_state != NOT_ALLOCATED channels, but GENI acquires +
  releases GPI channels PER TRANSFER, so at shutdown the software
  state is already clean while hardware event rings stay live.
  FIX v2 (committed, building): unconditional stop_chan + RESET +
  DE_ALLOC for every channel + dev_info marker. PLUS userspace
  safety net (both kexec paths, timeout-guarded): unbind I2C touch
  clients (himax/fts/goodix/...) then geni_i2c adapters pre-jump,
  so the remove path frees GPI channels even if .shutdown never
  runs on kexec.
  FIX v3 (committed, building): the EVENT RING is a separate hardware
  entity (freed only when the last data channel releases while
  ACTIVE) that v2 never touched — that is exactly what the new
  kernel's EV ALLOCATE hits. v3 adds GPI_EV_CMD_RESET + DEALLOC per
  GPII after the channel loop (precedent: gpi_free_chan_resources;
  no runtime-PM in this driver, so register access is safe).
  gpi_disable_interrupts. Safe for poweroff too (process context,
  existing timeout'd primitives). Test needs USB back.
- UNBIND IS POISON (reverted 2026-10-09): unbinding himax/GENI frees
  static DT pinctrl maps (oops in pinctrl_dt_free_maps via
  pinctrl_put on devm release, POISONED devres pointers), corrupting
  slab. Symptoms were oopses (#1 pinctrl, #3 dead himax thread),
  a SEGV in the rebind script, hard freezes and reboot loops.
  NEVER unbind i2c/geni pre-kexec or in stage-2. The EV/GPI
  shutdown stays (register-only, no pinctrl involvement).
- Modem DOG `stalled initialization` crash-loop after kexec ->
  no wlan0. THEORY (2026-10-08): remoteprocs (adsp/modem/cdsp)
  keep running across kexec; the new kernel cannot PIL-auth
  firmware already out of reset. FIX (committed, untested):
  offline each running remoteproc before kexec, both in
  switch_root.rb kexec_in_generation (upstream) and in the
  kexec-into-generation helper. New kernel boots them fresh.
  Same A/B isolation applies for verification.
- UPDATE: NOT deterministic. The next untethered reboot (same
  flashed stage-0, 2026-10-07) came up FULLY healthy: wlan0 with
  .244, himax touch present, zero modem/GPI errors, USB adb back.
  Score: 1 bad kexec boot, 1 good. Race- or state-dependent;
  the GPI .shutdown patch remains the right hardening regardless.
  Also resolves the old open item: adb-over-USB DOES re-enumerate
  after kexec boots (earlier absence was the dead cable).

History: a `kexec-into-generation` helper kexec'd from the running
system. Removed 2026-10-11, see Scope above.

Verified on-device (adb shell, booted via `fastboot boot`):
- Kernel has `CONFIG_KEXEC=y`, `CONFIG_KEXEC_FILE=y`
  (`devices/fairphone-fp4/kernel/config.aarch64:291-293`).
- `kexec` present at `/run/current-system/sw/bin/kexec`
  (`kexec-tools 2.0.32`, via NixOS system-path for `systemctl kexec`;
  no config change needed).
- `/proc/sys/kernel/kexec_load_disabled` = 0, nothing loaded.
- `/run/current-system/{kernel,initrd,kernel-params}` all exist;
  kernel store dir also carries `dtbs/qcom/sm7225-fairphone-fp4.dtb`
  (store Image.gz is clean; DTB is appended only at bootimg build).
- `gunzip` present; no `dtc`/`fdt-forward` (not needed, dtb ships).
- No persistent ramoops: backend exists and binds
  (`ramoops@ffc00000` in DT from Nura, `CONFIG_PSTORE_RAM=y`,
  `ffc00000.ramoops` bound, `/dev/pmsg0` accepts writes), but a
  pmsg marker did NOT survive `reboot bootloader` + `fastboot boot`
  (2026-10-07). Either the bootloader scrubs DRAM or ABL's
  `fastboot boot` load clobbers the region. So a failed kexec
  leaves no logs; diagnosis is screen-only. Possible follow-ups:
  different region, or flashed-boot (not `fastboot boot`)
  persistence test. Not worth it before the smoke test: a hang
  costs one fastboot cycle either way.
- Recovery detection needs NO `skip_initramfs` in cmdline
  (`boot/lib/hal/recovery.rb:19-29`); kexec cmdline must omit it so
  stage-1 shows the boot menu (15s timeout) and boots default.
- Cmdline must forward bootloader params the drivers need:
  `androidboot.*`, `msm_drm.dsi_display0`, `WifiMac`, and must NOT
  carry the old `init=/init` (set `init=<gen>/init` instead).

Proposed manual test (adb shell as root, same generation first):
  GEN=/run/current-system
  gunzip -c $GEN/kernel > /tmp/Image
  DTB=$(dirname $(readlink $GEN/kernel))/dtbs/qcom/sm7225-fairphone-fp4.dtb
  FWD=$(tr ' ' '\n' < /proc/cmdline | grep -E '^(androidboot\.|msm_drm\.|WifiMac)' | tr '\n' ' ')
  kexec -l /tmp/Image --initrd=$GEN/initrd --dtb=$DTB \
    --command-line "$(cat $GEN/kernel-params) $FWD init=$GEN/init mobile-nixos.kexec=yes mobile-nixos.generation=$GEN"
  kexec -e
Success = stage-1 menu on screen, adb back in ~1min. Either way
adb drops; keep a fastboot path open.

Goal: reboot into a newly built generation kernel from `ssh` /
on-device, without USB host + `fastboot boot`. Today every kernel
change needs a host; `fastboot boot` avoids flashing but still
tethers to USB.

Findings (mobile-nixos side, verified 2026-10-06):

- `mobile.quirks.supportsStage-0 = true` alone changes nothing on
  FP4. `android-bootimg` embeds the main (stage-1) initrd
  (`modules/system-types/android/default.nix:16-23`); only
  `u-boot` / `uefi` / `depthcharge` embed the stage-0 initrd.
  `will_kexec?` requires `STAGE == 0`
  (`boot/init/tasks/switch_root.rb:31`), so it stays false.
- FP4 has no recovery partition (`ab_partitions = true` implies
  `boot_as_recovery`, single `boot.img`; recovery is detected at
  runtime via `skip_initramfs` / `is_recovery`). There is no
  separate recovery kernel to keep fixed while swapping the rest.
- Wiring kexec for `android` type needs, at minimum: stage-0
  initrd in `boot.img`, `skip_initramfs` / `androidboot.*` cmdline
  forwarding in `kexec_in_generation` (currently drops them), and
  appended-DTB (`sm7225-fairphone-fp4.dtb`) handling in the
  `--dtb` / `fdt-forward` path. Precedent: stage-0 was disabled
  on pinephonepro for re-init breakage (`88a1abbd`).

Next: from a `fastboot boot`-ed system over `ssh` or `adb shell`
(stage-2 has adbd enabled), manually
`kexec --load /run/current-system/kernel
--initrd=/run/current-system/initrd --command-line "init=...
mobile-nixos.kexec=yes ..."`, then `kexec -e`, with serial /
ramoops ready. Same command over either transport; if it hangs
both go away, so keep a fastboot path open. Longer term the same
shape works from the stage-1 shell too: `adb push` a kernel+initrd
and `kexec` without touching the bootloader at all. That one
result decides whether auto-kexec in `boot.img` is worth building.
Needs `kexec-tools` in `systemPackages`.

## Boot watchdog (croshome#20)

Status: way 1 runs, 2026-12-29. Two reboots: armed at 7.18 s and
6.92 s, systemd took over at 9.93 s and 9.47 s (2.75 s and 2.55 s of
30 s), one boot each. User decided: arm the hardware watchdog as early
in the boot as possible; stage-0 waits for a flash (#50).

### Problem and what exists

A reboot hangs rarely (2026-12-08, 2026-12-28) after systemd-shutdown
and before stage-2's journald, and needs a hand reset. Today only
systemd's `RebootWatchdogSec=30s` (`hosts/fp4/default.nix`) arms the
watchdog, during shutdown; nothing runs it during boot.

Measured on fp4 (kernel 7.2, `qcom,apss-wdt-sm6350`), 2026-12-29:

- Ceiling 31 s: `max_tick_count 0xFFFFF / 32768 Hz`. The driver sets
  no `max_hw_heartbeat_ms`, so the core cannot stretch it. Default
  timeout 30 s.
- Not running at probe: the kernel never pings it on its own.
  `CONFIG_WATCHDOG_HANDLE_BOOT_ENABLED` and `watchdog.open_timeout`
  act only on a watchdog found running, so a cmdline arms nothing.
- A close without the magic `V` leaves it running with no pinger
  (`watchdog_need_worker` is false for an active device). Probe: the
  phone reset 30 s after a shell closed `/dev/watchdog0`.
- A bite resets and the phone boots back alone in under 40 s.
  `qcom_scm.download_mode` is off, so no crash-dump mode.
- Boot (kexec'd kernel): stage-1 init 3.5 s, rootfs mounted 6.8 s,
  `Target<SwitchRoot>` 6.87 s, switch_root 8.15 s, systemd 9.59 s.
  No prompt in stage-1; the 15 s boot menu is in stage-0.
- systemd's runtime watchdog, set live through D-Bus, survived a
  `daemon-reexec` (same boot, pinged after). One s2idle cycle passed
  (it woke after 1 s); `qcom_wdt_suspend`/`resume` stop and restart
  the watchdog in late suspend.

### Ways

1. **Chosen.** A stage-1 task arms the watchdog once the rootfs is
   mounted, just before switch_root; systemd's
   `RuntimeWatchdogSec=30s` takes it over in stage 2. No loop guard
   (see Reviews).
2. Only `RuntimeWatchdogSec=30s`. Simplest; covers from 9.6 s on and
   misses switch_root and systemd's start, where the hang may be.
3. Arm at stage-1 start (3.5 s, once `/dev` is up), decide the guard
   after the rootfs mount, disarm with `V` if the marker is there.
   Covers 3.4 s more, but the work before the mount can be slow and
   still healthy (first-boot auto_resize, a journal replay after a
   bite), so it can reset a working boot. Refused.
4. Arm in stage-0 before kexec: covers the kexec. Needs a boot.img
   flash (#50). The kexec'd kernel then finds it running and feeds it
   forever (`CONFIG_WATCHDOG_OPEN_TIMEOUT=0`), so it also needs
   `watchdog.open_timeout=25` in `boot.kernelParams`.
5. Write the enable register through `/dev/mem`: bypasses the driver.
   Refused.

Covered window with way 1: from 6.9 s in the kexec'd kernel to the
end of the boot, and every PID 1 or kernel hang after it. Not covered:
the bootloader, stage-0, the kexec itself, and stage-1 before the
rootfs mount. #20 stays open for those.

Evidence on where the hang is: on 2026-12-28 the hang came with
`RebootWatchdogSec=30s` armed, and that watchdog never fired. So the
hang most likely falls after the hardware reset: the bootloader,
stage-0, the kexec, or stage-1 before the mount. None of these is in
way 1's window. The ten pstore records (2026-12-28 12:43 on) all end
in a clean "Restarting system", so no hung kernel left a console.
Way 4 is the one that matters; way 1 is what can ship without hands.

### Who owns what

- Stage-1 task `Tasks::BootWatchdog` (`hosts/fp4/boot-watchdog.rb`):
  opens and closes `/dev/watchdog0`, only in a stage-1 with
  `mobile-nixos.kexec=yes` on the cmdline. `Tasks::SwitchRoot`
  depends on it, so it runs after `Target<SwitchRoot>` and before
  switch_root.
- PID 1: owns the device from its start, by `RuntimeWatchdogSec`.

### Waits

| Wait | Ends by | Limit | When the other side fails |
| --- | --- | --- | --- |
| Arm to systemd's open | systemd opens it in manager start | 30 s; stage-1 end to systemd's start measured 2.7 s | hang: bite, reset (the goal); slow: bite, reset again |
| PID 1 ping | systemd's event loop, every 15 s | 30 s | PID 1 stall over 30 s: reset |
| Shutdown | `RebootWatchdogSec` | 30 s | unchanged |
| Suspend | driver stops it in late suspend | none while asleep | resume restarts it |

### No loop guard

A guard protects only the span from the arm to systemd's open. That
span holds stage-2-init's activation and systemd's early start, which
measured 2.7 s (plus the time to the open) against 30 s. The slow
steps of stage-1 run before the arm. A guard would also leave the
retry boot after a real hang unprotected, which is the case this
exists for. A loop needs a stage 2 that cannot open the device: the
task closes its file before switch_root, and the systemd setting sits
next to the task in `default.nix`. Rolling back to an older generation
ends a loop, through stage-0's menu.

`daemon-reexec`, switch-root and soft-reboot disarm with `V` and open
the device again (systemd `core/main.c`), so a hang during a reexec is
not covered.

### Seen from outside

- `journalctl -k`: the task's `mobile-nixos-init` line, `armed` or
  `not armed`, and systemd's `Using hardware watchdog`.
- A bite prints `watchdog0: pretimeout event` a second before it (the
  bark interrupt), which pstore keeps.
- `systemctl show -p WatchdogDevice -p WatchdogLastPingTimestamp`.
- After a bite: stage-0 keeps the hung kernel's console in
  `/nix/var/log/pstore/N/`.

### Tests

1. Bite: done (probe above).
2. `daemon-reexec` and suspend under the runtime watchdog: done.
3. Deploy, reboot: the task logs `armed`; systemd logs `Using hardware
   watchdog` (measure that time against the arm); a second reboot also
   arms.
4. Deadline: an armed stage 2 that never opens it resets in 30 s
   (test 1 shows the mechanism).
5. A switch under the runtime watchdog (`daemon-reexec`): done live.

### Reviews

Two fresh reviews, 2026-12-29: one for faults, one for a simpler way.

| Finding | Decision | Reason |
| --- | --- | --- |
| Task order is not enforced: the scheduler sorts runnable tasks by name, and switch_root may run first and never return | accepted | `Tasks::SwitchRoot` depends on the task |
| The marker can go while nothing pings, so the guard still loops | accepted | guard removed |
| The guard costs the retry boot and adds four parts for a 2.7 s span | accepted | guard removed |
| No evidence the hangs fall in way 1's window | accepted | written above; way 4 is the one that matters |
| Stage-2-init runs activation inside the 30 s | accepted | measured within the 2.7 s; a first boot of a fresh image may reset once |
| Without kexec, stage-1 shows the menu after the arm | accepted | arm only with `mobile-nixos.kexec=yes` |
| Way 4 needs `watchdog.open_timeout` | accepted | written under way 4 |
| `daemon-reexec` is not covered while it runs | accepted | written under No loop guard |
| "2.7 s to the open" was not measured | accepted | test 3 measures it |
| Way 3 refused for the wrong reason | accepted | reason corrected |
| Use `WDIOC_GETBOOTSTATUS` as a guard | refused | no guard; mruby has no ioctl |
| Diff review: mode `"w"` creates a plain `/dev/watchdog0` if the driver has not probed, and then blocks systemd | accepted | open with `"r"` |
