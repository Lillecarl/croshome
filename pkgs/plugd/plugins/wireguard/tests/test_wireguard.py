from __future__ import annotations

import sys
from typing import TYPE_CHECKING

from plugd.plugin import bus_name, object_path
from plugd.supervisor import Spec
from plugd.testing import call, daemon
from plugd_wireguard import INTERFACE, Tunnel, WireGuard, tunnels

if TYPE_CHECKING:
    from pathlib import Path

WIREGUARD = (bus_name("wireguard"), object_path("wireguard"))

HANDSHAKES = (
    "backbone\tPEERA=\t1798510836\nbackbone\tPEERB=\t1798510900\nhome\tPEERC=\t0\n"
)
TRANSFERS = "backbone\tPEERA=\t100\t200\nbackbone\tPEERB=\t5\t7\nhome\tPEERC=\t0\t0\n"
ENDPOINTS = "backbone\tPEERA=\t192.0.2.1:51820\nbackbone\tPEERB=\t192.0.2.2:51820\nhome\tPEERC=\t(none)\n"


def test_a_tunnel_sums_its_peers_and_names_the_newest_handshakes_endpoint() -> None:
    found = tunnels(
        "backbone home\n", HANDSHAKES, TRANSFERS, ENDPOINTS, {"backbone": True}
    )
    assert found == [
        Tunnel("backbone", True, "192.0.2.2:51820", 1798510900, 105, 207, 2),
        Tunnel("home", False, "", 0, 0, 0, 1),
    ]


def test_a_tunnel_with_no_peers_is_listed_empty() -> None:
    assert tunnels("wg0\n", "", "", "", {}) == [Tunnel("wg0", False, "", 0, 0, 0, 0)]


def fake_tools(tmp_path: Path) -> dict[str, str]:
    """A ``wg`` that prints the fixtures, and an ``ip`` that records its arguments."""
    outputs = {
        "interfaces": "backbone home\n",
        "latest-handshakes": HANDSHAKES,
        "transfer": TRANSFERS,
        "endpoints": ENDPOINTS,
    }
    wg = tmp_path / "wg"
    wg.write_text(
        f"#!{sys.executable}\nimport sys\nOUT = {outputs!r}\nif 'dump' in sys.argv: sys.exit(9)\n"
        "sys.stdout.write(OUT[sys.argv[-1]])\n"
    )
    ip = tmp_path / "ip"
    ip.write_text(
        f"#!{sys.executable}\nimport sys\nopen({str(tmp_path / 'ip.log')!r}, 'a').write(' '.join(sys.argv[1:]) + '\\n')\n"
    )
    for tool in (wg, ip):
        tool.chmod(0o755)
    net = tmp_path / "net"
    for name, flags in (("backbone", "0x91"), ("home", "0x90")):
        (net / name).mkdir(parents=True)
        (net / name / "flags").write_text(f"{flags}\n")
    return {"wg": str(wg), "ip": str(ip), "net": str(net)}


async def test_the_bus_lists_tunnels_and_switches_one(
    bus_address: str, tmp_path: Path
) -> None:
    settings = fake_tools(tmp_path)
    async with daemon(
        bus_address, tmp_path / "state", [Spec("wireguard", WireGuard, settings)]
    ) as (_sup, client):
        rows = await call(client, *WIREGUARD, INTERFACE, "Tunnels")
        assert [[list(row) for row in rows[0]]] == [
            [
                ["backbone", True, "192.0.2.2:51820", 1798510900, 105, 207, 2],
                ["home", False, "", 0, 0, 0, 1],
            ]
        ]
        await call(client, *WIREGUARD, INTERFACE, "SetUp", "sb", ["home", True])
    assert (tmp_path / "ip.log").read_text() == "link set dev home up\n"
