# `adb reboot bootloader` → fastboot

Status: solved without adbd changes. `adb shell reboot bootloader`
works (proven: phone landed in fastboot). systemd's `reboot [ARG]`
writes the arg to `/run/systemd/reboot-param`, which shutdown passes
as the `RESTART2` reason; the bound qcom PON driver honors
`bootloader`. Same syscall the stage-1 recovery button makes.

The property-watcher plan below is obsolete and was never built.

## How it works on Android

Host sends service `reboot:bootloader` (`adb reboot bootloader`,
`reboot-bootloader`, `reboot-fastboot` aliases in client `commandline.cpp`).

Device side (`vendor/adb/daemon/services.cpp:300-301`, inside
`#if defined(__ANDROID__)` at `:293-331`):

- recovery build: `SetProperty("sys.powerctl", "reboot,<arg>")` for init.
- normal build: `StartSubprocess("/system/bin/reboot <arg>")`
  (`reboot_device()`, `:147-165`).

`android_reboot(RESTART2, arg)` (`core/libcutils/android_reboot.c`) is a raw
`reboot(2)` `LINUX_REBOOT_CMD_RESTART2` syscall carrying the reason string.

## Why it fails here

Two gaps, one per adbd source:

1. nixpkgs `pkgs/tools/misc/android-tools` (nmeum, v37.0.0) builds host
   `adb`/`fastboot` only — `vendor/CMakeLists.adb.txt` has no adbd target.
   The daemon sources ship in the tarball but never compile, and the
   `reboot:` branch doesn't exist on non-`__ANDROID__` builds anyway.
2. mobile-nixos actually runs `overlay/adbd` (ubports `android-tools-pkg`).
   Its `core/adb/services.c:116` `reboot_service()` only does
   `property_set("sys.powerctl", "reboot,<arg>")` then `pause()` forever.
   On Ubuntu Touch, Upstart watcher jobs
   (`debian/android-tools-adbd-reboot-watcher-*.conf`) turned that property
   into `reboot -f bootloader`. mobile-nixos (`modules/adb.nix`) starts no
   watcher, so the command hangs in `pause()`.

## Fix: property watcher script

Replicates the Ubuntu watcher jobs. Polls `sys.powerctl`, clears it, and
reboots with the reason string preserved (`reboot -f <arg>` issues
RESTART2; plain `systemctl reboot` drops it):

```sh
#!/bin/sh
while true; do
    val="$(getprop sys.powerctl 2>/dev/null)"
    case "$val" in
        reboot,bootloader|reboot,fastboot)
            setprop sys.powerctl ""
            sync
            reboot -f bootloader ;;
        reboot,recovery)
            setprop sys.powerctl ""
            sync
            reboot -f recovery ;;
        reboot,*|reboot)
            setprop sys.powerctl ""
            sync
            reboot -f ;;
    esac
    sleep 1
done
```

Run one copy next to each adbd instance (`modules/adb.nix`: stage-1 task
and stage-2 `systemd.services.adbd`).

## Caveat: bootloader must honor the reason

`RESTART2 "bootloader"` only lands in fastboot if the kernel/bootloader
passes it through (PSCI SYSTEM_RESET2 / qcom pon / lk2nd / U-Boot
`reboot-mode` DT node). Otherwise it's a plain reboot back into NixOS.

Next: wire the watcher into `modules/adb.nix` and test
`adb reboot bootloader` on one lk2nd device first.
