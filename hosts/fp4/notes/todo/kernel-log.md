# Kernel log reds (dmesg -l err,crit)

Triage of the error-level lines on a normal kexec boot (2026-10-10).

## Fixed
- `failed to load a630_sqe.fw` x3: msm is built in and asks in
  stage-1, the file was stage-2 only. Now in stage-1 firmware; GPU
  firmware loads at 1.92s.
- `thermal_zoneNN: Temperature check failed (-22)` for pa0/pa1,
  rfc-flash, quiet, chg-skin, conn, xo: adc-tm5 expected IIO_VAL_INT
  from iio_read_channel_processed(), which returns 0 since the
  iio_multiply_value fix. Kernel 0007 backports upstream 0c569e22020f.
- `gcc_camera_axi_clk status stuck at 'on'` WARN at CameraManager start
  and every stream stop: other masters vote the clock on. Kernel 0009
  skips its halt check, like newer GCC drivers do.
- GPI `CH STOP`/`CH_RESET` completion timeouts and RCU stalls during
  reboot: came from the GPI shutdown quiesce patch (dropped). Reboot to
  stage-0 adb went from 34s to 27s, zero timeouts in the saved console.
- kexec DTB (2026-10-11): generations booted with boot_b's DTB, because
  kexec-tools uses kexec_file_load, which on arm64 takes no DTB. Kernel
  0015 reads the next DTB from `kexec.dtb=<path>`, and stage-0 passes
  its fdt-forward output there. Stage-0 also forwarded `/memory`,
  which matches no node here (`memory@80000000`). The DTB then kept
  its zero-size memory, and every boot with it died within a second.
  That was also why the stage-0 kexec_load tests went dark. Proof: the
  live tree carries `mobile-nixos,stage-0`, MemTotal is 5.5 GB. A
  device-tree change now deploys as a generation, no boot_b flash.

- `cfg80211: failed to load regulatory.db` (2026-10-11): cfg80211 is
  built in and reads the db once at ~3s, in stage-1, with no retry.
  The db is now in stage-1 firmware, and `cfg80211.ieee80211_regdom=SE`
  is on the cmdline: `iw reg get` shows `country SE: DFS-ETSI`.
- `systemd: Failed to find module 'autofs4'`: `CONFIG_AUTOFS_FS=y`.

## Expected
- himax GPI `DMA txn failed` x3 at ~0.41s: the deferred touch probe
  (kernel 0006) before the panel is up. Touch registers at ~2.9s.
- `thermal-sensor-bat-therm: Thermal zone sensor register failed: -19`:
  info level by design; the sensor is an IIO converter for the fuel
  gauge, no zone references it.
- `qcom_scm: Assign memory protection call failed -22`: rmtfs re-assign
  across kexec, tolerated by kernel 0005.
- libprocessgroup, init, vold, LibBpfLoader, linkerconfig, logd,
  apexd, bpfloader, incfs, `cgroup: Unknown subsys`: Waydroid's Android
  userspace, not the kernel. About 230 of the 300 lines on 2026-10-11.
- himax `i_get_FW error code = -2`: the driver offers a touch firmware
  update from `Himax_firmware.bin`. None ships, so it keeps the flashed
  firmware. Good.
- aw882xx `monitor_set_vmax: dsp_msg_write error` (each stream start)
  and `aw_qcom_get_module_enable: read afe rx/tx failed` (mixer reads):
  the fork stubs the DSP path (`while (false ...)` in `awinic_dsp.c`),
  so every call returns -EINVAL. Mainline q6afe has no Awinic module.
  ipeak and gain still go to the amps over I2C; only the DSP vmax cap
  is lost.
- `pmic-typec: isr: tx_sig` x2: tcpm Hard Reset transmits. The host
  sends no PD Source_Capabilities, so tcpm tries a soft reset and two
  hard resets, then settles as a Type-C 3.0 A sink (tcpm debugfs log).
  The driver logs each Hard Reset at error level.
- dwc3 `request ... was not queued to ep0out` at ~9s: the gadget
  reconfigures between stage-1 and stage-2 adbd.

## Audit 2026-10-12 (generation 121, fresh boot from fastboot)

This boot came up healthy: healthcheck 20/21 once settled (modem
`sim-missing` is expected with no SIM), ADSP announced 11 QRTR
services, sound card present. The `fp4-healthcheck` kernel count
(273 err lines) is polluted by Waydroid's Android userspace writing
to kmsg; real kernel faults on this boot are:

- No `qcom-pon -EEXIST`, no CMA failure, no `cfg80211` or `a630_sqe`
  failure: 0035 and the earlier fixes hold on this boot.
- `DSI PLL` family (below) now also shows 5x `dsi0_pll_bit_clk:
  Zero divisor` WARNs at ~1.98 s via `dsi_link_clk_set_rate_6g` ->
  OPP -> `divider_recalc_rate`, plus one `__device_links_no_driver`
  WARN at ~12.2 s in the fastrpc compute-cb probe.
- `ath10k_snoc: invalid MAC address; choosing random`: the factory
  address is on the cmdline (`WifiMac=E8:78:29:xx:xx:xx`) but the
  driver still picks a random locally-administered address.
  Bluetooth already applies its factory address in userspace.
- `trace_event=qcom_glink:*,:mod:qrtr` is still on the cmdline and
  `0030` still exposes the q6afe debugfs prober: leftover debug from
  the silent-ADSP hunt, to remove once that fix is validated.
- One `rcu_preempt detected expedited stalls` (22 jiffies) at ~28 s
  under Waydroid load: watch, not yet a defect.

## Generation 122 (2026-10-13): most warnings gone

Deployed with 0036 (DSI divider), 0037 (fastrpc defer), the q6afe
debugfs removal, the factory Wi-Fi address and no `trace_event`.
Verified on-device: healthcheck 20/21 (modem passes on retry; its
first check races ModemManager probing), Wi-Fi carries the factory
address, `/sys/kernel/debug/q6afe` is gone, an ADSP stop/start
brings the card and its 11 QRTR services back, and the boot has
exactly 2 WARNINGs left — the `clk_core_disable`/`unprepare` pair
from the DSI orphan reparent below. The 5 divider WARNs and the
fastrpc device-links WARN are gone. The hunt that found this also
reproduced the dark hang: 3 healthy boots, then boot 4 dark with
no console, so the hang predates ramoops and 0035 stands as a
correct sysfs fix that is not the hang cure. Kernel 0038 (AW
module-enable on a stopped port reads as disabled) is built as
generation 123 and takes the AW `dsp_msg` errors with it.

## Generation 123 (2026-10-13): hang reproduces, warnings at floor

Generation 123 (0038 included) verified after one boot: healthcheck
20/21 with the modem present in `sim-missing`, AW `dsp_msg` errors
at zero, freeze/thaw of `hexagonrpcd` and the `pm_test` freezer
cycle clean with the ADSP still announcing afterwards. The 12-boot
series then ran: boots 1–3 healthy (factory Wi-Fi address, sound
card, 11 ADSP services; warnings 2, 2, 3 — the extra one is the
racy `device_links` warning), boot 4 dark with no stage-2 in
180 s. The early-boot hang is therefore still open and is the
blocker for calling this kernel pristine: roughly one warm reboot
in ten dies before ramoops. Everything else measured is at the
floor: the only warnings left on a good boot are the two DSI
orphan-reparent warnings, plus that one racy link warning.

## Open
- Early-boot hang (2026-10-11): 3 of about 30 reboots went dark, no
  USB, no network. The kept pstore console (stage-0 copies it to
  /nix/var/log/pstore/N) stops right after the qcom-pon -EEXIST
  failure, at the stage-0 timestamp (~0.56 s; generation kernels log
  it at ~0.24 s), also with initcall_debug. That failure unwound
  through reboot_mode_unregister(), which removed the other PON's
  sysfs device. Kernel 0035 fixes the error path; boot_b and
  generation 120 carry it. It did not end the hangs: boot 6 of the next
  series (2026-10-12) went dark and left no console at all (the kept
  record was the previous boot's shutdown), so it died before ramoops
  starts (~0.4 s) or in the bootloader. Recover a dark phone with
  boot-generation.nix (flashing.md).
- Out of scope (2026-10-11), kept for reference: kexec is only for
  booting (todo/kexec.md). Kexec from the full system loses USB: the
  QMP PHY re-init at the tcpm orientation set (~3.7s) times out, and
  stage-0 jumps pass that path. With either syscall. kexec_load: `qcom-qmp-combo-phy 88e8000.phy:
  phy initialization timed-out`, then `dwc3 ... failed to enable
  ep0out`; placement and `--no-checks` change nothing. kexec_file_load:
  stage-2 adbd fails with `udc: failed to start g1: -19`. Both also
  log an SMMU fault from SID 0x43 (qupv3_id_0: i2c0 or the Bluetooth
  UART still doing DMA) at ~1 s. Stage-0 is not affected.
  Never stop adbd in a test: it kills the control channel.
  Harness: `fp4.autoreboot` on the cmdline, or the flag file
  `/nix/var/fp4-autoreboot-once`, makes a boot save dmesg, journal
  and FDT under `/nix/var/log/autoreboot/` and reboot after 120 s.
  It only helps when the boot reaches multi-user.
- `cma: Failed to reserve 609 MiB`, CmaTotal 0: the config's 10% fits
  in no free range below 4 GiB (largest ~709 MiB, kernel inside it).
  `cma=256M` boots fine as stage-0 from ABL but the kexec'd generation
  kernel dies with it: dark, no USB, console stops after ~0.6s
  (2026-10-10, same kernel boots without it). Suspect the CMA area
  lands on memory kexec-tools used for the image/initrd/dtb. No
  consumer has needed CMA yet; leave it off until one does.
- `qcom-pon pmic@6:pon@1300 ... -EEXIST`: reboot-mode names its sysfs
  class device after the driver (`qcom-pon`), so the second PON
  (PMK8350) fails probe. Still in v7.3-rc5; documented ABI is
  `/sys/class/reboot-mode/<driver>/`. Costs nothing today (PMK8350
  pwrkey is disabled, reboot modes work through PM6350). Upstream
  naming decision; not patched locally.
- `DSI PLL(0) lock failed` + `dsi0_phy_pll_out_dsiclk already disabled`
  WARN at ~0.34s, kexec boots only: dispcc RCGs still parent on the
  DSI PLL from the previous kernel; registering the PHY clock provider
  reparents the orphans and prepares an unlocked PLL. Display works.
- q6afe `Unknown cmd 0x100f6`: benign LPASS vote the ADSP rejects
  (todo/sound.md).
