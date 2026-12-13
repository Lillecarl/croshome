"""Reboot for a remote caller, only into a boot that unlocks its disks unattended.

Method `tpm`: refuse unless every listed LUKS device has a systemd-tpm2 token.

Method `kexec`: kexec into the default generation, with a key for each LUKS
volume added to its initrd in RAM. systemd-cryptsetup finds
/etc/cryptsetup-keys.d/<volume>.key by itself when crypttab names no key file,
so the initrd on disk stays as it is, and a cold boot asks for the passphrase
as before.

Root runs this through sudo, with any arguments a caller gives, so no argument
may name a path or a program.
"""

from __future__ import annotations

import argparse
import getpass
import json
import os
import secrets
import shutil
import subprocess
import sys
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Final

CONFIG: Final = Path("@config@")
# The setuid wrapper by path: only it elevates, and a caller such as
# systemd-run may hand over a PATH without /run/wrappers/bin.
SUDO: Final = "/run/wrappers/bin/sudo"
# The stable path: sudo matches the command as the caller wrote it.
SELF: Final = "/run/current-system/sw/bin/ai-reboot"
WORK: Final = Path("/run/ai-reboot")
KEXEC_LOADED: Final = Path("/sys/kernel/kexec_loaded")
KEY_DIR: Final = "etc/cryptsetup-keys.d"
KEY_BYTES: Final = 64
CPIO_TRAILER: Final = "TRAILER!!!"
S_IFDIR: Final = 0o040000
S_IFREG: Final = 0o100000


class Method(StrEnum):
    TPM = "tpm"
    KEXEC = "kexec"


class Action(StrEnum):
    REBOOT = "reboot"
    CHECK = "check"
    ENROLL = "enroll"


class Fail(Exception):
    pass


@dataclass(frozen=True, slots=True)
class Tools:
    cryptsetup: str
    kexec: str
    systemctl: str


@dataclass(frozen=True, slots=True)
class Config:
    method: Method
    tpm2_devices: list[str]
    # Volume name, as the initrd's crypttab has it, to its device.
    kexec_devices: dict[str, str]
    key_file: Path
    system_profile: Path
    tools: Tools

    @classmethod
    def load(cls, path: Path) -> Config:
        raw = json.loads(path.read_text())
        return cls(
            method=Method(raw["method"]),
            tpm2_devices=list(raw["tpm2Devices"]),
            kexec_devices=dict(raw["kexec"]["devices"]),
            key_file=Path(raw["kexec"]["keyFile"]),
            system_profile=Path(raw["systemProfile"]),
            tools=Tools(**raw["tools"]),
        )


def run(
    argv: list[str], stdin: bytes | None = None
) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(argv, input=stdin, capture_output=True, check=False)


def cpio_newc(entries: list[tuple[str, int, bytes]]) -> bytes:
    """A newc archive of (name, mode, data), owned by root, mtime 0."""
    out = bytearray()
    for ino, (name, mode, data) in enumerate(
        [*entries, (CPIO_TRAILER, 0, b"")], start=1
    ):
        encoded = name.encode() + b"\0"
        nlink = 2 if mode & S_IFDIR else 1
        fields = (ino, mode, 0, 0, nlink, 0, len(data), 0, 0, 0, 0, len(encoded), 0)
        out += b"070701" + "".join(f"{field:08x}" for field in fields).encode()
        out += encoded
        out += b"\0" * (-len(out) % 4)
        out += data
        out += b"\0" * (-len(out) % 4)
    return bytes(out)


def key_archive(volumes: list[str], key: bytes) -> bytes:
    return cpio_newc(
        [
            (KEY_DIR, S_IFDIR | 0o700, b""),
            *(
                (f"{KEY_DIR}/{volume}.key", S_IFREG | 0o400, key)
                for volume in sorted(volumes)
            ),
        ]
    )


def tpm_problems(config: Config) -> list[str]:
    problems = []
    for device in config.tpm2_devices:
        dump = run(
            [config.tools.cryptsetup, "luksDump", "--dump-json-metadata", device]
        )
        if dump.returncode != 0:
            problems.append(
                f"{device} has no systemd-tpm2 token (not LUKS2), so the next boot waits for a passphrase"
            )
            continue
        tokens = json.loads(dump.stdout)["tokens"].values()
        if not any(token.get("type") == "systemd-tpm2" for token in tokens):
            problems.append(
                f"{device} has no systemd-tpm2 token, so the next boot waits for a passphrase"
            )
    return problems


def key_opens(config: Config, device: str) -> bool:
    test = run(
        [
            config.tools.cryptsetup,
            "open",
            "--test-passphrase",
            "--key-file",
            str(config.key_file),
            device,
        ]
    )
    return test.returncode == 0


def kexec_problems(config: Config) -> list[str]:
    key = config.key_file
    if not key.is_file():
        return [f"{key} is missing: run `ai-reboot enroll` with the LUKS passphrase"]
    info = key.stat()
    if info.st_uid != 0 or info.st_mode & 0o077:
        return [f"{key} is readable by others than root"]
    return [
        f"{key} does not open {device} ({volume}): run `ai-reboot enroll`"
        for volume, device in sorted(config.kexec_devices.items())
        if not key_opens(config, device)
    ]


def problems(config: Config) -> list[str]:
    match config.method:
        case Method.TPM:
            return tpm_problems(config)
        case Method.KEXEC:
            return kexec_problems(config)


def kexec_load(config: Config) -> Path:
    """Load the default generation for kexec, keys in its initrd. Returns it."""
    system = config.system_profile.resolve()
    WORK.mkdir(mode=0o700, exist_ok=True)
    WORK.chmod(0o700)
    initrd = WORK / "initrd"
    try:
        shutil.copyfile(system / "initrd", initrd)
        initrd.chmod(0o600)
        secrets_script = system / "append-initrd-secrets"
        if secrets_script.exists():
            appended = run([str(secrets_script), str(initrd)])
            if appended.returncode != 0:
                raise Fail(
                    f"append-initrd-secrets failed: {appended.stderr.decode().strip()}"
                )
        archive = key_archive(list(config.kexec_devices), config.key_file.read_bytes())
        # The kernel takes an uncompressed archive only at a 4-byte offset;
        # it skips the zeros before it.
        with initrd.open("ab") as out:
            out.write(b"\0" * (-initrd.stat().st_size % 4))
            out.write(archive)
        params = (system / "kernel-params").read_text().strip()
        loaded = run(
            [
                config.tools.kexec,
                "--load",
                str(system / "kernel"),
                f"--initrd={initrd}",
                f"--command-line=init={system}/init {params}",
            ]
        )
        if loaded.returncode != 0:
            raise Fail(f"kexec --load failed: {loaded.stderr.decode().strip()}")
    finally:
        initrd.unlink(missing_ok=True)
    if KEXEC_LOADED.read_text().strip() != "1":
        raise Fail("kexec --load succeeded, but the kernel has nothing loaded")
    return system


def reboot(config: Config, check: bool) -> None:
    if not check:
        os.execv(config.tools.systemctl, [config.tools.systemctl, "reboot"])
    found = problems(config)
    if found:
        raise Fail(
            "\n".join([*found, "--no-check reboots through the firmware anyway."])
        )
    match config.method:
        case Method.TPM:
            os.execv(config.tools.systemctl, [config.tools.systemctl, "reboot"])
        case Method.KEXEC:
            system = kexec_load(config)
            print(f"ai-reboot: kexec into {system}", file=sys.stderr)
            done = run([config.tools.systemctl, "kexec"])
            if done.returncode != 0:
                run([config.tools.kexec, "--unload"])
                raise Fail(f"systemctl kexec failed: {done.stderr.decode().strip()}")


def read_passphrase() -> bytes:
    if sys.stdin.isatty():
        return getpass.getpass("LUKS passphrase: ").encode()
    data = sys.stdin.buffer.read()
    return data.removesuffix(b"\n")


def enroll(config: Config) -> dict[str, list[str]]:
    if config.method != Method.KEXEC:
        raise Fail("enroll is for the kexec method")
    key = config.key_file
    key.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    if not key.exists():
        fd = os.open(key, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o400)
        with os.fdopen(fd, "wb") as out:
            out.write(secrets.token_bytes(KEY_BYTES))
    missing = {
        volume: device
        for volume, device in config.kexec_devices.items()
        if not key_opens(config, device)
    }
    if missing:
        passphrase = read_passphrase()
        for volume, device in sorted(missing.items()):
            # The key is random, so a slow KDF adds nothing but boot time.
            added = run(
                [
                    config.tools.cryptsetup,
                    "luksAddKey",
                    "--key-file=-",
                    "--pbkdf",
                    "pbkdf2",
                    "--pbkdf-force-iterations",
                    "1000",
                    device,
                    str(key),
                ],
                stdin=passphrase,
            )
            if added.returncode != 0:
                raise Fail(
                    f"luksAddKey on {device} ({volume}) failed: {added.stderr.decode().strip()}"
                )
    return {
        "enrolled": sorted(missing),
        "already": sorted(set(config.kexec_devices) - set(missing)),
    }


def parse(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="ai-reboot",
        description="Reboot only into a boot that unlocks its disks unattended.",
    )
    parser.add_argument(
        "action",
        nargs="?",
        type=Action,
        choices=list(Action),
        default=Action.REBOOT,
        help="reboot (default); check: JSON, ready or not; enroll: add the kexec key to each LUKS device",
    )
    parser.add_argument(
        "--no-check",
        action="store_true",
        help="reboot through the firmware without checking; the disk may wait for its passphrase",
    )
    return parser.parse_args(argv)


def main() -> int:
    args = parse(sys.argv[1:])
    if os.geteuid() != 0:
        os.execv(SUDO, [SUDO, "-n", SELF, *sys.argv[1:]])
    config = Config.load(CONFIG)
    try:
        match args.action:
            case Action.REBOOT:
                reboot(config, check=not args.no_check)
            case Action.CHECK:
                found = problems(config)
                print(
                    json.dumps(
                        {"method": config.method, "ready": not found, "problems": found}
                    )
                )
                return 1 if found else 0
            case Action.ENROLL:
                print(json.dumps(enroll(config)))
    except Fail as error:
        for line in str(error).splitlines():
            print(f"ai-reboot: {line}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
