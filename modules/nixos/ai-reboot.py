"""Reboot for a remote caller, only into a boot that unlocks its disks unattended.

Method `tpm`: refuse unless every listed LUKS device has a systemd-tpm2 token.

Method `kexec`: refuse unless the kexec key opens every listed LUKS device,
then `systemctl kexec`. prepare-kexec.service (./kexec.nix) carries the key
to the next initrd in RAM.

Root runs this through sudo, with any arguments a caller gives, so no argument
may name a path or a program.
"""

from __future__ import annotations

import argparse
import getpass
import json
import os
import secrets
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
KEY_BYTES: Final = 64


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
    systemctl: str


@dataclass(frozen=True, slots=True)
class Config:
    method: Method
    tpm2_devices: list[str]
    # Volume name, as the initrd's crypttab has it, to its device.
    kexec_devices: dict[str, str]
    # None unless the method is kexec.
    key_file: Path | None
    tools: Tools

    @classmethod
    def load(cls, path: Path) -> Config:
        raw = json.loads(path.read_text())
        key_file = raw["kexec"]["keyFile"]
        return cls(
            method=Method(raw["method"]),
            tpm2_devices=list(raw["tpm2Devices"]),
            kexec_devices=dict(raw["kexec"]["devices"]),
            key_file=Path(key_file) if key_file is not None else None,
            tools=Tools(**raw["tools"]),
        )

    @property
    def key(self) -> Path:
        if self.method != Method.KEXEC or self.key_file is None:
            raise Fail("this is for the kexec method")
        return self.key_file


def run(
    argv: list[str], stdin: bytes | None = None
) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(argv, input=stdin, capture_output=True, check=False)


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
            str(config.key),
            device,
        ]
    )
    return test.returncode == 0


def kexec_problems(config: Config) -> list[str]:
    key = config.key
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


def reboot(config: Config, check: bool) -> None:
    systemctl = config.tools.systemctl
    if not check:
        os.execv(systemctl, [systemctl, "reboot"])
    found = problems(config)
    if found:
        raise Fail(
            "\n".join([*found, "--no-check reboots through the firmware anyway."])
        )
    match config.method:
        case Method.TPM:
            os.execv(systemctl, [systemctl, "reboot"])
        case Method.KEXEC:
            os.execv(systemctl, [systemctl, "kexec"])


def read_passphrase() -> bytes:
    if sys.stdin.isatty():
        return getpass.getpass("LUKS passphrase: ").encode()
    data = sys.stdin.buffer.read()
    return data.removesuffix(b"\n")


def enroll(config: Config) -> dict[str, list[str]]:
    key = config.key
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
