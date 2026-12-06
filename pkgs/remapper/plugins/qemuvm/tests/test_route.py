from __future__ import annotations

import errno
from typing import TYPE_CHECKING

import anyio
from evdev import InputEvent, ecodes
from qemuvm.qmp import QmpError
from remapper.testing import Sink
from remapper_qemuvm import Qemuvm
from remapper_qemuvm.config import Guest, Host, QemuvmSettings
from remapper_qemuvm.route import Mode, Router
from remapper_qemuvm.vm import INPUT_ID, input_linux, stopped

if TYPE_CHECKING:
    from qemuvm.qmp import Json

PATH = "/dev/input/event30"
SETTINGS = QemuvmSettings.model_validate(
    {
        "unit": "qemuvm-win.service",
        "qmp": "/run/qemuvm-win/remapper.qmp",
        "forward": [{"vendor": "1c4f", "product": "0083"}],
    }
)


class Node:
    def __init__(self, *, busy: bool = False) -> None:
        self.grabbed = False
        self.busy = busy

    def grab(self) -> None:
        if self.busy:
            raise OSError(errno.EBUSY, "busy")
        self.grabbed = True

    def ungrab(self) -> None:
        if not self.grabbed:
            raise OSError(errno.EINVAL, "not grabbed")
        self.grabbed = False


def ev(etype: int, code: int, value: int) -> InputEvent:
    return InputEvent(0, 0, etype, code, value)


def test_host_forwards_nothing_and_grabs_nothing() -> None:
    sink, node = Sink(), Node()
    router = Router(sink, PATH)
    router.add(node)
    router.handle(ev(ecodes.EV_KEY, ecodes.KEY_A, 1))
    assert sink.events == []
    assert not node.grabbed


def test_guest_grabs_forwards_and_releases_on_return() -> None:
    sink, node = Sink(), Node()
    router = Router(sink, PATH)
    router.add(node)
    router.to_guest()
    assert node.grabbed
    for e in [
        ev(ecodes.EV_MSC, ecodes.MSC_SCAN, 4),
        ev(ecodes.EV_KEY, ecodes.KEY_A, 1),
        ev(ecodes.EV_REL, ecodes.REL_X, 5),
        ev(ecodes.EV_SYN, ecodes.SYN_REPORT, 0),
        ev(ecodes.EV_SYN, ecodes.SYN_DROPPED, 0),
    ]:
        router.handle(e)
    assert sink.events == [
        (ecodes.EV_KEY, ecodes.KEY_A, 1),
        (ecodes.EV_REL, ecodes.REL_X, 5),
        (ecodes.EV_SYN, ecodes.SYN_REPORT, 0),
    ]
    sink.events.clear()
    router.to_host()
    assert sink.events == [
        (ecodes.EV_KEY, ecodes.KEY_A, 0),
        (ecodes.EV_SYN, ecodes.SYN_REPORT, 0),
    ]
    assert not node.grabbed
    assert router.mode is Mode.HOST


def test_node_plugged_in_while_in_guest_is_grabbed() -> None:
    router = Router(Sink(), PATH)
    router.to_guest()
    node = Node()
    router.add(node)
    assert node.grabbed


def test_busy_node_does_not_stop_the_switch() -> None:
    router = Router(Sink(), PATH)
    busy, free = Node(busy=True), Node()
    router.add(busy)
    router.add(free)
    router.to_guest()
    router.to_host()
    assert router.mode is Mode.HOST
    assert not free.grabbed


class FakeVm:
    """QEMU's QMP, holding the objects added to it."""

    def __init__(self, objects: dict[str, Json] | None = None) -> None:
        self.objects = dict(objects or {})
        self.calls: list[str] = []

    async def execute(self, command: str, arguments: Json | None = None) -> object:
        self.calls.append(command)
        args = arguments or {}
        object_id = str(args.get("id"))
        if command == "object-del":
            if self.objects.pop(object_id, None) is None:
                raise QmpError(command, {"class": "GenericError"})
        elif command == "object-add":
            if object_id in self.objects:
                raise QmpError(command, {"class": "GenericError"})
            self.objects[object_id] = args
        return {}


def routed(vm: FakeVm | None) -> tuple[Qemuvm, Router]:
    plugin = Qemuvm(SETTINGS, follow=False)
    plugin.vm = vm
    router = plugin.router = Router(Sink(), PATH)
    return plugin, router


def test_guest_attaches_once_and_replaces_a_stale_input() -> None:
    vm = FakeVm({INPUT_ID: input_linux("/dev/input/event9")})
    plugin, router = routed(vm)
    anyio.run(plugin, Guest())
    assert router.mode is Mode.GUEST
    assert vm.objects == {INPUT_ID: input_linux(PATH)}
    anyio.run(plugin, Host())
    anyio.run(plugin, Guest())
    assert vm.calls == ["object-del", "object-add"]


def test_guest_stays_on_host_when_the_vm_is_off() -> None:
    plugin, router = routed(None)
    anyio.run(plugin, Guest())
    assert router.mode is Mode.HOST


def test_stopped() -> None:
    assert stopped({"event": "SHUTDOWN", "data": {"guest": True}})
    assert not stopped({"event": "RESET"})
