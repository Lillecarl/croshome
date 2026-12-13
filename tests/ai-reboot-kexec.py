"""ai-reboot kexecs into a generation whose initrd unlocks LUKS with no passphrase.

alice holds no passphrase: she reaches ai-reboot through its sudo rule. The
passphrase goes in once, at enroll. The next boot comes through kexec, not the
firmware, and its initrd opens the disk from the key ai-reboot put there.
"""

from __future__ import annotations

import json

import anyio
from vivarium_runner import Machine, MachineError, Machines

BACK_WITHIN = 300
# The first call after a reboot goes to the agent of the guest that went
# down; a short timeout keeps that from costing the whole command timeout.
POLL_TIMEOUT = 5
DISK = "/dev/disk/by-id/virtio-secret"
PASSPHRASE = "vivarium"
# systemd's status line; at loglevel=4 the shutdown's and the kernel's own
# kexec messages never reach the console.
KEXEC_CONSOLE = r"Reached target .*Reboot via kexec"


async def boot_id(vm: Machine, timeout: float | None = None) -> str:
    return (
        await vm.succeed("cat /proc/sys/kernel/random/boot_id", timeout=timeout)
    ).stdout.strip()


async def next_boot(vm: Machine, after: str) -> None:
    with anyio.fail_after(BACK_WITHIN):
        while True:
            await anyio.sleep(2)
            try:
                if await boot_id(vm, POLL_TIMEOUT) != after:
                    return
            except MachineError, OSError:
                continue


async def as_alice(vm: Machine, command: str) -> tuple[int, dict[str, object] | str]:
    done = await vm.execute(f"su - alice -c '{command}'")
    try:
        return done.returncode, json.loads(done.stdout)
    except json.JSONDecodeError:
        return done.returncode, done.stdout + done.stderr


async def test(vms: Machines) -> None:
    vm = vms.one
    locked = vms.settings["locked"]

    rc, out = await as_alice(vm, "ai-reboot check")
    assert rc == 1, f"check passed with no key: {out}"
    assert isinstance(out, dict) and "is missing" in str(out["problems"]), out
    rc, out = await as_alice(vm, "ai-reboot")
    assert rc == 1, f"ai-reboot rebooted with no key: {out}"
    print("[test] ai-reboot refuses with no kexec key", flush=True)

    await vm.succeed(
        f"printf %s {PASSPHRASE} | cryptsetup luksFormat --batch-mode --pbkdf pbkdf2 {DISK} -"
    )
    rc, out = await as_alice(vm, f"printf %s {PASSPHRASE} | ai-reboot enroll")
    assert rc == 0 and out == {"enrolled": ["secret"], "already": []}, out
    rc, out = await as_alice(vm, "ai-reboot enroll < /dev/null")
    assert rc == 0 and out == {"enrolled": [], "already": ["secret"]}, out
    mode = (
        await vm.succeed("stat -c %a:%U /var/lib/ai-reboot/kexec.key")
    ).stdout.strip()
    assert mode == "400:root", mode
    rc, out = await as_alice(vm, "ai-reboot check")
    assert rc == 0 and isinstance(out, dict) and out["ready"], out
    print("[test] enroll adds the key once, and check then passes", flush=True)

    await vm.succeed(f"nix-env --profile /nix/var/nix/profiles/system --set {locked}")
    await vm.succeed(f"{locked}/bin/switch-to-configuration boot")
    first = await boot_id(vm)
    # Detached, so the command returns before the agent goes down.
    await vm.succeed(
        "systemd-run --uid=alice --on-active=1 /run/current-system/sw/bin/ai-reboot"
    )
    await vm.wait_for_console_text(KEXEC_CONSOLE, timeout=BACK_WITHIN)
    await next_boot(vm, first)

    booted = (await vm.succeed("readlink /run/booted-system")).stdout.strip()
    assert booted == locked, f"booted {booted}, not locked"
    # Only the initrd's crypttab names the volume, so stage 2 cannot have
    # opened it.
    await vm.succeed("test -b /dev/mapper/secret")
    await vm.fail("test -e /etc/cryptsetup-keys.d/secret.key")
    await vm.fail("ls -d /run/prepare-kexec.*")
    print(
        "[test] kexec booted locked, and its initrd opened the disk with no passphrase",
        flush=True,
    )

    second = await boot_id(vm)
    await vm.succeed("systemd-run --on-active=1 systemctl kexec")
    await next_boot(vm, second)
    await vm.succeed("test -b /dev/mapper/secret")
    loaded = (await vm.succeed("journalctl -b -1 -u prepare-kexec --no-pager")).stdout
    assert "with a key for: secret" in loaded, loaded
    print("[test] a plain `systemctl kexec` carries the key too", flush=True)
