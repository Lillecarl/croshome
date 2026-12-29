from __future__ import annotations

import sys
from typing import TYPE_CHECKING

import pytest
from dbus_fast import DBusError
from plugd.plugin import bus_name, object_path
from plugd.supervisor import Spec
from plugd.testing import call, daemon
from plugd_wireguard import (
    INTERFACE,
    Profile,
    Tunnel,
    WireGuard,
    alternatives,
    imported_uuid,
    merged,
    terse_fields,
    tunnels,
    wireguard_profiles,
)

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


UUID = "0b9f3e3c-6f39-4c4f-9d4e-2a1b8c7d6e5f"
PROFILES = (
    f"{UUID}:wireguard:/etc/NetworkManager/system-connections/away.nmconnection\n"
    "1c2d3e4f-0000-4000-8000-000000000000:wireguard:\n"
    "2d3e4f50-0000-4000-8000-000000000000:802-11-wireless:/etc/x\\:y.nmconnection\n"
)


def test_terse_fields_unescape_colons_and_backslashes() -> None:
    assert terse_fields("a\\:b:c\\\\:") == ["a:b", "c\\", ""]


def test_only_saved_wireguard_profiles_count() -> None:
    assert wireguard_profiles(PROFILES) == [UUID]


def test_a_profile_the_kernel_lacks_is_listed_down() -> None:
    up = Tunnel("backbone", True, "192.0.2.1:51820", 5, 1, 2, 1)
    assert merged([up], ["backbone", "away"]) == [
        up,
        Tunnel("away", False, "", 0, 0, 0, 0),
    ]


def test_profiles_holding_the_same_address_are_alternatives() -> None:
    profiles = {
        "backbone": Profile("a", "10.44.0.5/32"),
        "backbone-443": Profile("b", "10.44.0.5/32"),
        "home": Profile("c", "192.0.2.9/32"),
        "bare": Profile("d", ""),
        "bare-too": Profile("e", ""),
    }
    assert alternatives("backbone-443", profiles) == ["backbone"]
    assert alternatives("home", profiles) == []
    assert alternatives("bare", profiles) == []


async def test_bringing_one_up_takes_its_alternatives_down_first(
    bus_address: str, tmp_path: Path
) -> None:
    settings = fake_tools(tmp_path)
    nmcli = tmp_path / "nmcli"
    held = {
        "a": "backbone\n10.44.0.5/32",
        "b": "backbone-443\n10.44.0.5/32",
        "c": "home\n192.0.2.9/32",
    }
    listed = "".join(f"{uuid}:wireguard:/run/{uuid}.nmconnection\n" for uuid in held)
    nmcli.write_text(
        f"#!{sys.executable}\nimport sys\nargs = sys.argv[1:]\n"
        f"open({str(tmp_path / 'nmcli.log')!r}, 'a').write(' '.join(args) + '\\n')\n"
        f"if args[:1] == ['--terse']: sys.stdout.write({listed!r})\n"
        f"elif args[:1] == ['--get-values']: print({held!r}[args[-1]])\n"
    )
    async with daemon(
        bus_address, tmp_path / "state", [Spec("wireguard", WireGuard, settings)]
    ) as (_sup, client):
        await call(client, *WIREGUARD, INTERFACE, "SetUp", "sb", ["backbone-443", True])
    switches = [
        line
        for line in (tmp_path / "nmcli.log").read_text().splitlines()
        if " connection up " in f" {line}" or " connection down " in f" {line}"
    ]
    assert switches == ["connection down a", "--wait 15 connection up b"]


def test_the_import_reply_names_the_new_profile() -> None:
    assert imported_uuid(f"Connection 'away' ({UUID}) successfully added.\n") == UUID
    assert imported_uuid("Error: failed\n") is None


def fake_tools(tmp_path: Path) -> dict[str, str]:
    """A ``wg`` that prints the fixtures, and an ``ip`` and ``nmcli`` that
    record their arguments. ``nmcli`` knows one profile, ``away``, and copies
    an imported file to ``imported.conf``.
    """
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
    nmcli = tmp_path / "nmcli"
    nmcli.write_text(
        f"#!{sys.executable}\nimport shutil, sys\nargs = sys.argv[1:]\n"
        f"open({str(tmp_path / 'nmcli.log')!r}, 'a').write(' '.join(args) + '\\n')\n"
        f"if args[:1] == ['--terse']: sys.stdout.write({PROFILES!r})\n"
        "elif args[:1] == ['--get-values']: print('away')\n"
        "elif args[1:2] == ['import']:\n"
        f"    shutil.copy(args[-1], {str(tmp_path / 'imported.conf')!r})\n"
        f"    print(\"Connection 'x' ({UUID}) successfully added.\")\n"
    )
    for tool in (wg, ip, nmcli):
        tool.chmod(0o755)
    net = tmp_path / "net"
    for name, flags in (("backbone", "0x91"), ("home", "0x90")):
        (net / name).mkdir(parents=True)
        (net / name / "flags").write_text(f"{flags}\n")
    return {"wg": str(wg), "ip": str(ip), "nmcli": str(nmcli), "net": str(net)}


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
                ["away", False, "", 0, 0, 0, 0],
            ]
        ]
        await call(client, *WIREGUARD, INTERFACE, "SetUp", "sb", ["home", True])
        await call(client, *WIREGUARD, INTERFACE, "SetUp", "sb", ["away", True])
    assert (tmp_path / "ip.log").read_text() == "link set dev home up\n"
    assert f"--wait 15 connection up {UUID}\n" in (tmp_path / "nmcli.log").read_text()


async def test_import_hands_the_config_to_networkmanager_with_autoconnect_off(
    bus_address: str, tmp_path: Path
) -> None:
    config = "[Interface]\nPrivateKey = FAKE\nAddress = 192.0.2.2/32\n"
    async with daemon(
        bus_address,
        tmp_path / "state",
        [Spec("wireguard", WireGuard, fake_tools(tmp_path))],
    ) as (_sup, client):
        reply = await call(
            client, *WIREGUARD, INTERFACE, "Import", "ss", ["phone", config]
        )
        assert reply == [UUID]
    assert (tmp_path / "imported.conf").read_text() == config
    log = (tmp_path / "nmcli.log").read_text()
    assert "connection import type wireguard file " in log
    assert "/phone.conf\n" in log
    assert f"connection modify {UUID} connection.autoconnect no\n" in log


async def test_import_refuses_a_name_that_is_no_interface_name(
    bus_address: str, tmp_path: Path
) -> None:
    async with daemon(
        bus_address,
        tmp_path / "state",
        [Spec("wireguard", WireGuard, fake_tools(tmp_path))],
    ) as (_sup, client):
        with pytest.raises(DBusError):
            await call(client, *WIREGUARD, INTERFACE, "Import", "ss", ["../etc", "x"])
        with pytest.raises(DBusError):
            await call(client, *WIREGUARD, INTERFACE, "Import", "ss", ["away", "x"])
    assert not (tmp_path / "imported.conf").exists()
