"""Runs the macdesk VM beside the virtiofsd that serves it the Nix store.

Both desktops boot from the same disk, so run one at a time. Arguments this
does not know go to QEMU.
"""

from __future__ import annotations

import argparse
import os
import signal
import socket
import subprocess
import sys
import tempfile
from pathlib import Path


def main() -> int:
    parser = argparse.ArgumentParser(prog="macdesk", description=__doc__)
    parser.add_argument("--vm", required=True, help=argparse.SUPPRESS)
    parser.add_argument("--virtiofsd", required=True, help=argparse.SUPPRESS)
    parser.add_argument(
        "--window", action="store_true", help="a window, not the whole screen"
    )
    args, qemu_args = parser.parse_known_args()

    state = Path(
        os.environ.get("MACDESK_STATE") or Path.home() / ".local/state/macdesk"
    )
    state.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory(prefix="macdesk-") as runtime:
        store_socket = Path(runtime) / "store.sock"
        # Listening before either process starts, so neither waits for the other.
        with socket.socket(socket.AF_UNIX) as listener:
            listener.bind(str(store_socket))
            listener.listen()
            virtiofsd = subprocess.Popen(
                [
                    args.virtiofsd,
                    f"--fd={listener.fileno()}",
                    "--shared-dir=/nix/store",
                    "--readonly",
                    # The others need root on macOS.
                    "--sandbox=none",
                    "--cache=always",
                    # On macOS each file the guest knows holds a descriptor here.
                    # A plain listing of the store must not open all of it.
                    "--no-readdirplus",
                    "--log-level=warn",
                ],
                pass_fds=[listener.fileno()],
            )
        try:
            vm = subprocess.Popen(
                [args.vm, *qemu_args],
                env=os.environ
                | {
                    "MACDESK_FULLSCREEN": "off" if args.window else "on",
                    "MACDESK_STATE": str(state),
                    "MACDESK_STORE_SOCKET": str(store_socket),
                    "NIX_DISK_IMAGE": str(state / "root.qcow2"),
                },
            )
            signal.signal(signal.SIGTERM, lambda *_: vm.terminate())
            # The terminal sends Ctrl+C to QEMU as well, and this waits for it.
            signal.signal(signal.SIGINT, lambda *_: None)
            return vm.wait()
        finally:
            virtiofsd.terminate()
            virtiofsd.wait()


if __name__ == "__main__":
    sys.exit(main())
