"""A qemuvm VM: start and stop it, pass USB devices through, route input into it."""

from __future__ import annotations

import contextlib
import logging
from pathlib import Path
from typing import TYPE_CHECKING, ClassVar, Final, Protocol

import anyio
from evdev import UInput, ecodes
from qemuvm import qmp
from remapper.inputs import read, watch
from remapper.plugin import Plugin
from remapper.process import run

from .config import Guest, Host, QemuvmSettings, UsbAttach, UsbDetach, VmStart, VmStop
from .route import GUEST_KEYS, GUEST_NAME, GUEST_RELS, HOST_NAME, Router
from .vm import INPUT_ID, input_linux, stopped, usb_host, usb_id

if TYPE_CHECKING:
    from anyio.abc import TaskStatus
    from evdev import InputDevice
    from qemuvm.qmp import Json
    from remapper.config import Action
    from remapper.process import Runner

    from .route import Writer

log = logging.getLogger(__name__)

USB_DEVICES: Final = Path("/sys/bus/usb/devices")
# The QMP socket exists only while the VM runs, and nothing announces it.
CONNECT_RETRY: Final = 1


class Vm(Protocol):
    async def execute(self, command: str, arguments: Json | None = None) -> object: ...


def plugged(root: Path = USB_DEVICES) -> set[tuple[str, str]]:
    """(vendor, product) of every USB device the host has now."""
    found: set[tuple[str, str]] = set()
    for dev in root.iterdir():
        try:
            found.add(
                (
                    (dev / "idVendor").read_text().strip(),
                    (dev / "idProduct").read_text().strip(),
                )
            )
        except FileNotFoundError:
            continue
    return found


class Qemuvm(Plugin[QemuvmSettings]):
    Settings: ClassVar = QemuvmSettings
    actions: ClassVar = (VmStart, VmStop, UsbAttach, UsbDetach, Guest, Host)

    def __init__(
        self,
        settings: QemuvmSettings,
        run: Runner = run,
        *,
        guest: tuple[Writer, str] | None = None,
        follow: bool = True,
        usb_root: Path = USB_DEVICES,
    ) -> None:
        """`guest` is the device the VM reads and its path; by default a new uinput device."""
        super().__init__(settings, run)
        self.guest = guest
        self.follow = follow
        self.usb_root = usb_root
        # None until serve() has the guest device, and when nothing is forwarded.
        self.router: Router | None = None
        # The running VM; None while it is off.
        self.vm: Vm | None = None
        # The evdev path the VM reads, on this connection.
        self.input: str | None = None
        # usb-host ids attached on this connection: KP2 detaches only these.
        self.attached: set[str] = set()
        # One device change at a time: an attach racing a detach leaves either.
        self.vm_lock = anyio.Lock()

    async def serve(
        self, *, task_status: TaskStatus[None] = anyio.TASK_STATUS_IGNORED
    ) -> None:
        async with anyio.create_task_group() as tg:
            if self.follow:
                tg.start_soon(self.follow_vm)
            if self.settings.forward:
                await tg.start(self.route)
            task_status.started()

    async def route(
        self, *, task_status: TaskStatus[None] = anyio.TASK_STATUS_IGNORED
    ) -> None:
        with contextlib.ExitStack() as stack:
            guest = self.guest or new_guest(stack)
            remap = new_host if self.settings.caps_as_ctrl_esc else None
            router = self.router = Router(*guest, remap)

            async def forwarded(dev: InputDevice) -> None:
                if remap is not None:
                    await all_up(dev)
                node = router.add(dev)
                try:
                    await read(dev, lambda event: router.handle(event, node))
                finally:
                    router.remove(node)

            task_status.started()
            await watch(self.settings.forward, forwarded)

    async def __call__(self, action: Action) -> None:
        unit = self.settings.unit
        match action:
            case VmStart():
                await self.run(["systemctl", "start", "--no-block", unit])
            case VmStop():
                # The unit's stop asks the guest to power down.
                await self.run(["systemctl", "stop", "--no-block", unit])
            case UsbAttach():
                await self.usb(attach=True)
            case UsbDetach():
                await self.usb(attach=False)
            case Guest():
                if self.router is not None:
                    async with self.vm_lock:
                        if not await self.attach_input(self.router.path):
                            return
                    self.router.to_guest()
                await self.usb(attach=True)
            case Host():
                if self.router is not None:
                    self.router.to_host()
                await self.usb(attach=False)

    async def execute(self, command: str, arguments: Json) -> bool:
        """Whether the VM did `command`; a failure is logged."""
        if self.vm is None:
            log.warning("%s: the VM is not running", command)
            return False
        try:
            await self.vm.execute(command, arguments)
        except (ConnectionError, qmp.QmpError) as e:
            log.warning("%s", e)
            return False
        return True

    async def attach_input(self, path: str) -> bool:
        """Whether the VM reads `path` now."""
        if self.vm is not None and self.input == path:
            return True
        # A previous run of the daemon may have left one on another path.
        if self.vm is not None:
            with contextlib.suppress(ConnectionError, qmp.QmpError):
                await self.vm.execute("object-del", {"id": INPUT_ID})
        if not await self.execute("object-add", input_linux(path)):
            return False
        self.input = path
        return True

    async def usb(self, *, attach: bool) -> None:
        if not self.settings.vm_usb or self.vm is None:
            return
        here = plugged(self.usb_root) if attach else None
        async with self.vm_lock:
            for device in self.settings.vm_usb:
                name = usb_id(device)
                if not attach:
                    if name in self.attached:
                        self.attached.discard(name)
                        await self.execute("device_del", {"id": name})
                    continue
                if name in self.attached:
                    continue
                # A device the host lacks would only add a QEMU error to the log.
                if here is not None and (device.vendor, device.product) not in here:
                    log.info("%s: not plugged in", device.label)
                    continue
                if await self.execute("device_add", usb_host(device)):
                    self.attached.add(name)

    async def follow_vm(self) -> None:
        """Hold the VM's QMP socket, and route input back to the host when the VM stops."""
        while True:
            try:
                async with qmp.connect(self.settings.qmp) as vm:
                    self.vm, self.input = vm, None
                    self.attached.clear()
                    log.info("connected to %s", self.settings.unit)
                    async for event in vm.events:
                        if stopped(event):
                            self.to_host()
            except OSError, anyio.EndOfStream, anyio.IncompleteRead:
                pass
            if self.vm is not None:
                log.info("%s is gone", self.settings.unit)
                self.vm = None
                self.to_host()
            await anyio.sleep(CONNECT_RETRY)

    def to_host(self) -> None:
        if self.router is not None:
            self.router.to_host()


async def all_up(dev: InputDevice) -> None:
    """Until no key of `dev` is down: after a grab the host would never see it go up."""
    while dev.active_keys():
        await anyio.wait_readable(dev.fd)
        with contextlib.suppress(BlockingIOError):
            for _ in dev.read():
                pass


def new_host(dev: InputDevice) -> UInput:
    """The device the host reads instead of `dev`.

    With no vendor and product of `dev`: a copy of those matches `forward`.
    """
    capabilities = dev.capabilities()
    keys = set(capabilities.get(ecodes.EV_KEY, []))
    if ecodes.KEY_CAPSLOCK in keys:
        keys |= {ecodes.KEY_LEFTCTRL, ecodes.KEY_ESC}
    events = {ecodes.EV_KEY: sorted(keys)}
    if rels := capabilities.get(ecodes.EV_REL):
        events[ecodes.EV_REL] = rels
    return UInput(events, name=HOST_NAME)


def new_guest(stack: contextlib.ExitStack) -> tuple[Writer, str]:
    device = stack.enter_context(
        UInput(
            {ecodes.EV_KEY: GUEST_KEYS, ecodes.EV_REL: GUEST_RELS},
            name=GUEST_NAME,
        )
    )
    if device.device is None:
        msg = "uinput made no event node for the guest device"
        raise RuntimeError(msg)
    return device, device.device.path
