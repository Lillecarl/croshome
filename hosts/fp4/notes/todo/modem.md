# Modem / WLAN after kexec — elimination doc

## Symptom
- All remoteprocs report `running`, but no `wlan0`; modem crash-loops:
  `DOG detects stalled initialization` ~65s after each boot, recovery,
  repeat forever (crash #1, #2, #3, …).
- `ath10k_snoc` bound to `18800000.wifi`, modules loaded, FW files present
  (incl. `.zst` + `CONFIG_FW_LOADER_COMPRESS_ZSTD=y`), DT `status="okay"`,
  all regulator suppliers present — yet zero ath10k dmesg lines.

## Chain (established)
1. `qcom_rmtfs_mem efe01000.memory: assign memory failed` at 0.218s
   (TZ `qcom_scm_assign_mem` → -22). No `/dev/*rmtfs*`, rmtfs daemon dead.
2. Modem FW boots but never finishes init without EFS/rmtfs → DOG stall.
3. `ath10k_snoc` FW bring-up waits on the modem-hosted `wlfw` QMI service
   → wifi stays silent while modem loops. (Wifi silence is a *symptom*,
   not a second bug — revisit only if wlan0 still missing after modem is up.)

## Root cause (confirmed by logs)
- The rmtfs TZ assign is a **double-assign across kexec**: stage-0 (same
  built-in driver, same DTB) assigns `{HLOS,MSS_MSA}` first and succeeds
  (stage-0 log has NO assign failure); stage-2 re-assigns identical perms
  and TZ rejects with EINVAL (re-assign of identical perms is rejected;
  release-to-HLOS first would be needed, but kexec never runs remove).
- NOT a DT bug: node shape matches every other qcom DT (client-id 1,
  MSS_MSA, no guard pages); NOT a cold-boot bug (stage-0 succeeds).

## Fix
- 0005: tolerate `-EINVAL` from the rmtfs TZ assign and continue probe.
  The region is already in the desired `{HLOS,MSS}` state from stage-0,
  so the cdev is fully usable. Worst case (genuinely bad range) = status
  quo (modem still DOGs).
- After switch: restart rmtfs userspace daemon (it failed at boot for
  missing cdev), watch modem leave the DOG loop, then check wlan0.

## Verdict (verified on device)
- 0005 live: `assign memory rejected (-22), region already shared;
  continuing`; `/dev/qcom_rmtfs_mem1` exists, `rmtfs.service` running.
- Zero DOG crashes (was every ~65s); modem up since 29s.
- `wlan0` UP/LOWER_UP; `nmcli` scan returns real networks.
- Modem + WLAN are FUNCTIONAL. No boot.img rebuild needed: stage-0
  (old kernel) is the first assigner and succeeds; stage-2 tolerates.
- M1: stage-0 never probed (different DT?) → stage-2 is first assigner and
  TZ rejects for another reason (ownership/carveout). Test: instrument.
- M2: modem needs more than rmtfs (tqftpserv/tags, sysmon, time service).
  Test: compare with cold-boot dmesg of a known-good setup.
- M3: wifi needs its own fix independent of modem (BDF/QMI). Test only
  after modem stays up > 3 min with no DOG.

## switch-to-configuration stops ModemManager (2026-10-11)
ModemManager.service has `Requires=polkit.service`. A switch that
restarts polkit stops ModemManager with it and never starts it again,
so `mmcli -L` finds no modem until `systemctl start ModemManager` or a
reboot. Boots are not affected.
