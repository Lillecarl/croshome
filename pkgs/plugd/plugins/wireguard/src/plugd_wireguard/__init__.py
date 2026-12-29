"""WireGuard tunnels: each one's state for the phone shell, and a switch.

The kernel holds the state, and ``wg`` reads it only as root, so plugd reads
it for the shell. The reader runs ``wg show all <field>`` once per field,
never ``wg show all dump``, which also prints each interface's private key.
Public keys stay inside plugd too: the shell sees names, endpoints, the
newest handshake and the byte counts.

A tunnel can also be a NetworkManager profile. NetworkManager then owns the
interface: the switch goes through ``nmcli connection up``/``down``, never
``ip link``, and a profile that is down is listed with no kernel state.
``Import`` hands a wg-quick config to NetworkManager's own importer, so the
mapping to profile settings is NetworkManager's, not a copy of it.
"""

from __future__ import annotations

import re
import subprocess
from dataclasses import dataclass
from typing import TYPE_CHECKING, Annotated, Final

import anyio
from dbus_fast import DBusError, ErrorType
from dbus_fast.annotations import DBusBool, DBusSignature, DBusStr
from dbus_fast.service import ServiceInterface, dbus_method
from plugd import Context, NoReply, Plugin, caller
from plugd.manager import MANAGE_ACTION

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping

INTERFACE: Final = "dev.lillecarl.plugd.WireGuard1"

IFF_UP: Final = 0x1
NO_ENDPOINT: Final = "(none)"
#: A kernel interface name, as wg-quick takes it from the config's file name.
IFNAME: Final = re.compile(r"[A-Za-z0-9_=+.-]{1,15}")
#: Seconds ``nmcli connection up`` waits; a tunnel comes up without its peer.
NMCLI_WAIT: Final = "15"

#: name, up, endpoint, newest handshake (Unix s), bytes in, bytes out, peers.
TunnelRows = Annotated[list[list[object]], DBusSignature("a(sbsttti)")]


@dataclass(frozen=True, slots=True)
class Tunnel:
    name: str
    up: bool
    #: The endpoint of the peer with the newest handshake, ``host:port``; empty without one.
    endpoint: str
    #: The newest handshake of any peer, in Unix seconds; 0 is never.
    handshake_s: int
    rx_bytes: int
    tx_bytes: int
    peers: int


def _rows(text: str, columns: int) -> list[list[str]]:
    return [
        row for line in text.splitlines() if len(row := line.split("\t")) == columns
    ]


def tunnels(
    names: str, handshakes: str, transfers: str, endpoints: str, up: dict[str, bool]
) -> list[Tunnel]:
    """Each interface from the outputs of ``wg show`` *interfaces*, and
    ``wg show all`` *latest-handshakes*, *transfer* and *endpoints*.
    """
    newest: dict[str, tuple[int, str]] = {}
    for name, peer, seconds in _rows(handshakes, 3):
        if name not in newest or int(seconds) > newest[name][0]:
            newest[name] = (int(seconds), peer)
    received: dict[str, int] = {}
    sent: dict[str, int] = {}
    peers: dict[str, int] = {}
    for name, _peer, rx, tx in _rows(transfers, 4):
        received[name] = received.get(name, 0) + int(rx)
        sent[name] = sent.get(name, 0) + int(tx)
        peers[name] = peers.get(name, 0) + 1
    at: dict[tuple[str, str], str] = {
        (name, peer): "" if endpoint == NO_ENDPOINT else endpoint
        for name, peer, endpoint in _rows(endpoints, 3)
    }
    result = []
    for name in names.split():
        seconds, peer = newest.get(name, (0, ""))
        endpoint = at.get((name, peer)) or next(
            (found for (each, _), found in at.items() if each == name and found), ""
        )
        result.append(
            Tunnel(
                name=name,
                up=up.get(name, False),
                endpoint=endpoint,
                handshake_s=seconds,
                rx_bytes=received.get(name, 0),
                tx_bytes=sent.get(name, 0),
                peers=peers.get(name, 0),
            )
        )
    return result


def terse_fields(line: str) -> list[str]:
    """One line of ``nmcli --terse``: fields split at ``:``, ``\\:`` and ``\\\\`` unescaped."""
    fields = [""]
    escaped = False
    for char in line:
        if escaped:
            fields[-1] += char
            escaped = False
        elif char == "\\":
            escaped = True
        elif char == ":":
            fields.append("")
        else:
            fields[-1] += char
    return fields


def wireguard_profiles(text: str) -> list[str]:
    """The UUIDs of saved WireGuard profiles, from ``nmcli --terse --fields
    UUID,TYPE,FILENAME connection show``. A profile with no file is one
    NetworkManager made for an interface it found, not one to switch.
    """
    return [
        fields[0]
        for line in text.splitlines()
        if len(fields := terse_fields(line)) == 3
        and fields[1] == "wireguard"
        and fields[2]
    ]


def merged(kernel: list[Tunnel], profiles: Iterable[str]) -> list[Tunnel]:
    """The kernel's tunnels, then each profile's interface the kernel lacks, down."""
    names = {tunnel.name for tunnel in kernel}
    return kernel + [
        Tunnel(name, False, "", 0, 0, 0, 0) for name in profiles if name not in names
    ]


@dataclass(frozen=True, slots=True)
class Profile:
    uuid: str
    #: ``ipv4.addresses`` as nmcli prints it; empty for none.
    addresses: str


def alternatives(name: str, profiles: Mapping[str, Profile]) -> list[str]:
    """The other profiles holding *name*'s addresses: the same tunnel through
    another endpoint, of which one runs at a time, as two would hold one
    address and one route.
    """
    own = profiles[name].addresses
    return [
        other
        for other, profile in profiles.items()
        if other != name and own and profile.addresses == own
    ]


#: ``Connection 'wg0' (UUID) successfully added.``
_ADDED: Final = re.compile(r"\(([0-9a-f-]{36})\)")


def imported_uuid(stdout: str) -> str | None:
    """The new profile's UUID in what ``nmcli connection import`` prints."""
    found = _ADDED.search(stdout)
    return found[1] if found else None


class WireGuardInterface(ServiceInterface):
    def __init__(self, plugin: WireGuard) -> None:
        super().__init__(INTERFACE)
        self._plugin = plugin

    @dbus_method(name="Tunnels")
    async def list_tunnels(self) -> TunnelRows:
        """Each tunnel: name, up, endpoint, newest handshake (Unix s), bytes in, bytes out, peers."""
        return [
            [t.name, t.up, t.endpoint, t.handshake_s, t.rx_bytes, t.tx_bytes, t.peers]
            for t in await self._plugin.read()
        ]

    @dbus_method(name="SetUp")
    async def set_up(self, name: DBusStr, up: DBusBool) -> NoReply:
        """Bring tunnel *name* up or down. Its keys and peers stay on the interface."""
        await self._plugin.ctx.authorize(caller(), MANAGE_ACTION)
        await self._plugin.set_up(name, up)

    @dbus_method(name="Import")
    async def import_config(self, name: DBusStr, config: DBusStr) -> DBusStr:
        """Save wg-quick *config* as NetworkManager profile *name* and return
        its UUID. *name* is the interface name. The keys go only to
        NetworkManager's profile file. Autoconnect goes off right after the
        import, which cannot set it, so NetworkManager may already have
        started the tunnel once.
        """
        await self._plugin.ctx.authorize(caller(), MANAGE_ACTION)
        return await self._plugin.import_config(name, config)


class WireGuard(Plugin):
    @dataclass(frozen=True, slots=True)
    class Config:
        wg: str = "wg"
        ip: str = "ip"
        #: Empty: no NetworkManager, so no profiles and no import.
        nmcli: str = ""
        net: str = "/sys/class/net"

    def __init__(self, ctx: Context) -> None:
        super().__init__(ctx)
        config = ctx.config
        if not isinstance(config, WireGuard.Config):
            raise TypeError(config)
        self.config = config
        ctx.export(WireGuardInterface(self))

    async def run(self) -> None:
        await anyio.sleep_forever()

    async def _wg(self, *args: str) -> str:
        result = await anyio.run_process([self.config.wg, "show", *args])
        return result.stdout.decode()

    async def _up(self, name: str) -> bool:
        try:
            flags = await (anyio.Path(self.config.net) / name / "flags").read_text()
        except OSError:
            return False
        return bool(int(flags, 16) & IFF_UP)

    async def _nmcli(self, *args: str) -> str:
        result = await anyio.run_process([self.config.nmcli, *args])
        return result.stdout.decode()

    async def profiles(self) -> dict[str, Profile]:
        """Each saved WireGuard profile, by its interface name."""
        if not self.config.nmcli:
            return {}
        try:
            listed = await self._nmcli(
                "--terse", "--fields", "UUID,TYPE,FILENAME", "connection", "show"
            )
            found = {}
            for uuid in wireguard_profiles(listed):
                values = await self._nmcli(
                    "--get-values",
                    "connection.interface-name,ipv4.addresses",
                    "connection",
                    "show",
                    uuid,
                )
                name, _, addresses = values.partition("\n")
                found[name.strip()] = Profile(uuid, addresses.strip())
        except (OSError, subprocess.CalledProcessError) as error:
            self.ctx.log.warning("NetworkManager profiles unread: %s", error)
            return {}
        return found

    async def read(self) -> list[Tunnel]:
        names = await self._wg("interfaces")
        kernel = tunnels(
            names,
            await self._wg("all", "latest-handshakes"),
            await self._wg("all", "transfer"),
            await self._wg("all", "endpoints"),
            {name: await self._up(name) for name in names.split()},
        )
        return merged(kernel, await self.profiles())

    async def set_up(self, name: str, up: bool) -> None:
        state = "up" if up else "down"
        profiles = await self.profiles()
        profile = profiles.get(name)
        if profile is not None:
            if up:
                for other in alternatives(name, profiles):
                    # Not running is fine: nmcli then exits 10.
                    await anyio.run_process(
                        [self.config.nmcli, "connection", "down", profiles[other].uuid],
                        check=False,
                    )
            await self._nmcli("--wait", NMCLI_WAIT, "connection", state, profile.uuid)
        elif name in (await self._wg("interfaces")).split():
            await anyio.run_process([self.config.ip, "link", "set", "dev", name, state])
        else:
            raise DBusError(ErrorType.INVALID_ARGS, f"no WireGuard interface {name}")
        self.ctx.log.info("tunnel %s %s", name, state)

    async def import_config(self, name: str, config: str) -> str:
        if not self.config.nmcli:
            raise DBusError(ErrorType.NOT_SUPPORTED, "no NetworkManager to import into")
        if not IFNAME.fullmatch(name):
            raise DBusError(ErrorType.INVALID_ARGS, f"not an interface name: {name}")
        if name in {tunnel.name for tunnel in await self.read()}:
            raise DBusError(ErrorType.INVALID_ARGS, f"a tunnel {name} exists")
        async with anyio.TemporaryDirectory() as directory:
            # The importer takes the interface name from the file name.
            path = anyio.Path(directory) / f"{name}.conf"
            await path.write_text(config)
            # stderr can quote the config, keys included: it stays out of the
            # error and the log.
            done = await anyio.run_process(
                [
                    self.config.nmcli,
                    "connection",
                    "import",
                    "type",
                    "wireguard",
                    "file",
                    str(path),
                ],
                check=False,
            )
        uuid = imported_uuid(done.stdout.decode())
        if done.returncode != 0 or uuid is None:
            self.ctx.log.warning(
                "NetworkManager refused config %s (exit %s)", name, done.returncode
            )
            raise DBusError(ErrorType.FAILED, "NetworkManager refused the config")
        await self._nmcli("connection", "modify", uuid, "connection.autoconnect", "no")
        self.ctx.log.info("tunnel %s imported", name)
        return uuid
