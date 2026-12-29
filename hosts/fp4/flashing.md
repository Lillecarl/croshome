# Flashing the FP4 images

Build from the croshome root: `nix build --file . fp4.outputs.default`.
The `fp4` entry in `../../default.nix` fixes the device and system.

Domicile's engine needs a builder with pynixd's impure cache, and only
Chromium builds may rent the aws-arm-big machine. `chromium-pool.nix` routes
those builds, and only those, to it:

    pynix build --option pynixd-route "$(cat hosts/fp4/chromium-pool.nix)" --file . --attr fp4.outputs.default

Add `--dry-run` first: it says how many builds go to the pool. Do not pass
`--option builders pynixd-pool://aws-arm-big`, which sends every build there.

## What goes where

- `boot.img` (kernel + initrd, ~33 MB): booted, not flashed, for testing.
  `fastboot boot result/boot.img` (from the bootloader menu).
- `system.img` (full userspace: hello was 2.3 GB, Plasma is 7.7 GB):
  flashed to the **userdata** partition. Stage-1 finds it by filesystem
  label (`/dev/disk/by-label/...`), so the slot does not matter.

Without `system.img` on the phone, stage-1 has no rootfs and the boot
dies with a dead screen and no USB.

## The >2 GiB fastboot trap

`fastboot flash userdata <raw.img>` fails with
`Failed reading from userdata` for raw images around 2 GiB and up
(verified: 64 MB works, 2.1 GB fails, even of zeroes). `-S` does not help.
Convert to Android sparse format first, which takes a streaming send path:

```
python3 hosts/fp4/raw2sparse.py result/system.img /tmp/system.sparse.img
fastboot flash userdata /tmp/system.sparse.img
```

`userdata` is a physical (non-logical) partition, so flashing must happen
in **fastbootd**, not the bootloader: `fastboot reboot fastboot`.
Erasing first is fine (`fastboot erase userdata`); unlock already wiped it.

## Iteration loop

adbd runs on the phone (stage-1 and stage-2), so with the phone booted:

```
adb reboot bootloader
fastboot boot result/boot.img        # test kernel/initrd, no flashing
```

`bin/remote-boot <host>` automates this when the phone hangs off another
machine. `adb shell` gives root for logs (`journalctl -b`).

## Booting a chosen generation from fastboot

When a generation does not boot, boot an older one straight from the
bootloader. Nothing is flashed:

```
nix build --file hosts/fp4/boot-generation.nix --argstr generation 113
fastboot boot result
```

`generation` is a number or a store path. Then make it the default
again with `nix-env -p /nix/var/nix/profiles/system --switch-generation 113`.

## Builder notes

The `filesystem-image` derivation assembles the whole system closure on
the **builder**, so it needs disk there: closure + staging copy + image
(Plasma: ~6 GB closure, ~8 GB image). The host-store `vz-builder` VM
builds on its 125 GB disk (`/build`), which is fine. The upstream
`linux-builder-vz` VM builds on a 5.9 GB tmpfs `/build` and cannot
assemble images this size. Fastboot USB runs ~7 MB/s, so a 7 GB image
takes ~4 minutes to flash.
