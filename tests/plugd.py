"""plugd's system instance answers wheel, refuses others, and polkit gates its manager.

The bus policy comes from the venv's own plugin list, so a plugin it
lacks would be unreachable even for wheel: the Greet call proves the list
reached the policy.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from vivarium_runner import Machine, Machines

HELLO = "dev.lillecarl.plugd.Hello /dev/lillecarl/plugd/hello dev.lillecarl.plugd.Hello1 Greet"
MANAGER = "dev.lillecarl.plugd /dev/lillecarl/plugd dev.lillecarl.plugd.Manager1"


async def as_user(vm: Machine, user: str, command: str) -> tuple[int, str]:
    result = await vm.execute(f"runuser -u {user} -- {command} 2>&1")
    return result.returncode, result.stdout


async def test(vms: Machines) -> None:
    vm = vms.one
    await vm.wait_for_unit("plugd.service")

    code, out = await as_user(vm, "alice", f"busctl --system call {HELLO}")
    assert code == 0 and out.startswith('s "hej, :1.'), out

    code, out = await as_user(vm, "bob", f"busctl --system call {HELLO}")
    assert code != 0 and "Access denied" in out, out

    code, out = await as_user(vm, "bob", f"busctl --system call {MANAGER} Stop s hello")
    assert code != 0, out

    code, out = await as_user(vm, "alice", f"busctl --system call {MANAGER} Stop s hello")
    assert code == 0, out
    code, out = await as_user(vm, "alice", f"busctl --system call {MANAGER} List")
    assert code == 0 and '"hello" "stopped" ""' in out, out
    code, out = await as_user(vm, "alice", f"busctl --system call {MANAGER} Start s hello")
    assert code == 0, out
    code, out = await as_user(vm, "alice", f"busctl --system call {HELLO}")
    assert code == 0, out

    await vm.wait_until_succeeds("systemctl --user --machine alice@ is-active plugd.service", timeout=60)
    code, out = await as_user(
        vm,
        "alice",
        f"env DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/$(id -u alice)/bus busctl --user call {HELLO}",
    )
    assert code == 0 and out.startswith('s "hello, :1.'), out
