# Pushing system updates without reflashing

`./nix-forward` exposes the phone's nix daemon on a local unix
socket (adb forward + socat), so small iterations skip the 4-minute
`system.img` reflash. Kernel/initrd changes still need `fastboot boot`
(they live outside the system closure).

`./nix-bridge` does the same with nothing left running: Nix starts it per
connection as an ssh-ng store's `remote-program`, and for `localhost` it
runs it directly, with no ssh:

```
store="ssh-ng://localhost?remote-program=$PWD/hosts/fp4/nix-bridge"
nix store info --store "$store"
nix copy --no-check-sigs --to "$store" /tmp/fp4-toplevel
```

## One-time setup per change

Build the toplevel locally (downloads the closure from cache on first run):

```
nix build --file . fp4.config.system.build.toplevel --out-link /tmp/fp4-toplevel
```

## Push, switch, boot

```
# Copies only paths missing on the phone. --no-check-sigs: the phone
# trusts no binary cache (it is offline) and would reject the import.
# env -u NIX_REMOTE: the source must be the local daemon, not the phone.
./nix-forward env -u NIX_REMOTE \
  nix copy --to unix:///tmp/fp4-nix.sock --no-check-sigs /tmp/fp4-toplevel

adb shell "nix-env -p /nix/var/nix/profiles/system --set $(readlink /tmp/fp4-toplevel)"
adb shell "/nix/var/nix/profiles/system/bin/switch-to-configuration switch"
```

Then either `switch` live (works for services and files; the GPU driver
only probes at boot, so firmware/driver changes need a reboot) or reboot
into the new generation.

## Rebooting

`adb reboot` boots slot B's **stock Android** `boot_b` against our
`userdata` and bootloops. Always reboot to the bootloader and boot our
image, then pick the newest generation in the stage-1 list:

```
adb shell reboot bootloader
fastboot boot result/boot.img
```

To make the phone self-booting, flash our `boot.img` to the current
slot (`fastboot flash boot_b boot.img`). The bootloader itself is never
touched, so stock can always be restored with factory images.

## Troubleshooting the forward

- `./nix-forward` self-tests with `nix store info` (10s cap)
  and cleans up on exit. A healthy link answers instantly.
- Stale runs leave a socat squatting on `/tmp/fp4-nix.sock` and a dead
  forward behind: `kill` the socat, `rm -f /tmp/fp4-nix.sock`,
  `adb forward --remove tcp:30250`, retry.
- adbd runs as root, so the daemon sees us as trusted (`Trusted: 1`).
- `nix store ping` is deprecated; the script uses `nix store info`.
