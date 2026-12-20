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
