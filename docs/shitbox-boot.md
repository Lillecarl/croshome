# shitbox: boot failures and recovery

The disk layout is at the top of `hosts/shitbox/hardware.nix`.

## 2026-12-30: emergency mode on every boot

**Cause.** `/srv` became a required mount on 2026-12-07. It is a thin LV, and
the initrd activates only `pool/nixos` and `pool/swap`. `lvm-activate-rest`
activated the other LVs, but after `local-fs.target`, and that target waited
for `/srv`. LVM does not activate them itself in stage 2: it logs
`VG pool finished` and skips the group. `/srv` timed out after 90 s,
`local-fs.target` failed, and systemd started emergency mode. Root has no
password, so that shell gives no access.

The machine did not reboot until 2026-12-20, so the fault stayed hidden for
13 days. A switch does not show it, because the LVs are already active then.

**Prevention**, in `hosts/shitbox/hardware.nix`:

- `lvm-activate-rest` runs before every mount on an LV that the initrd leaves
  inactive. The list comes from `fileSystems`.
- An assertion fails the build when such a mount has no `nofail`.
- After a change to a mount or an LV, reboot while someone is at the machine.

## The passphrase prompt

Two more faults ended in emergency mode, both in the initrd:

- The root device had a 90 s limit, typing time included (2026-12-20). It is
  45 minutes now.
- `cryptsetup` allowed three attempts, and the TPM's refusal used one
  (2026-12-30). `tries=0` removes the limit.

## Rescue

1. `pynix build --file . --attr installer`, then write the ISO to a USB stick.
   It accepts lillecarl's SSH keys and has the thin-pool tools.
2. The ISO is not signed. In the ASUS firmware set **Boot > Secure Boot > OS
   Type** to **Other OS**. Do not clear or install keys.
3. Boot the stick, run `nmtui`, then ssh in as root.
4. `cryptsetup open /dev/disk/by-id/md-name-any:root-part1 crypted`, then
   `vgchange -aay pool`. Mount `/dev/pool/nixos` with `subvol=rootfs`, `/home`,
   `/nix` and `/var`, and `USBEFI2` on `/boot`.
5. Read the journal first:
   `journalctl -D <var>/log/journal --list-boots`.
6. Afterwards set OS Type back to **Windows UEFI mode**.

To build inside the installed system, `nixos-enter` is not enough for the Nix
daemon: a build that adds store paths from its sandbox fails in a chroot. Run
the daemon with `systemd-run -p RootDirectory=/mnt -p MountAPIVFS=yes`.

## The TPM asks for the passphrase again

The key is bound to PCR 7, the Secure Boot state. Enrol it again:

```sh
sudo systemd-cryptenroll --wipe-slot=tpm2 --tpm2-device=auto --tpm2-pcrs=7 \
  /dev/disk/by-id/md-name-any:root-part1
```

The key from 2026-11-19 was refused on every boot from 2026-11-23. The reason
is not known. The one from 2026-12-30 worked on the next boot.
