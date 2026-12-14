# The gaming VM on shitbox

Read this when the work touches `hosts/shitbox/vfio.nix`, the RTX 3060, or the
Windows guest `win11`. The fan side lives in `pkgs/pyfan/README.md`.

## No libvirt

The VM is `qemuvm-win11.service`. `modules/nixos/qemuvm.nix` builds the whole
QEMU command line, and `pkgs/qemuvm` runs it in three steps:

| step | as | does |
| --- | --- | --- |
| `prepare` (ExecStartPre) | root | stops `nvidia-compute.target`, refuses while `/dev/nvidia*` is held, moves the PCI devices to vfio-pci, gives the user `/dev/vfio/14` and the disk, seeds state, allocates hugepages, pins the host slices to CPUs 5,11 |
| `run` (ExecStart) | lillecarl | swtpm, passt, virtiofsd, then QEMU paused; pins each vCPU thread over QMP, then continues. SIGTERM asks Windows to power down |
| `release` (ExecStopPost) | root | undoes `prepare`; runs even when `prepare` failed |

- `systemctl start/stop qemuvm-win11` works as lillecarl without sudo (polkit).
- State: `/var/lib/qemuvm/win11` (`OVMF_VARS.fd`, `tpm/`). Seeded once from
  libvirt's `win11-4` files in `/var/lib/libvirt`, which stay on disk.
- QMP: `/run/qemuvm-win11/qmp.sock` belongs to the launcher, and
  `remapper.qmp` to the remapper's qemuvm plugin. QEMU serves one client per
  socket.
- The guest hardware copies libvirt's command line for `win11-4` (machine
  type, UUID, MAC, PCI addresses), so Windows sees the same machine. Network
  is passt (user mode), because the host is on Wi-Fi and has no bridge.
- Smoke-tested 2026-12-06 without passthrough: all helpers, both QMP
  sockets, vCPU pinning and a clean exit. First boot with the card the same
  day: Windows, NVRAM, TPM, numpad routing and shutdown all worked.
- No network in the guest was Mullvad VPN in Windows, not passt: its device
  was revoked, so it sat in its blocked state and let only its own API
  through. Auto-connect is off now (2026-12-06). To debug the guest network,
  add `--pcap /run/qemuvm-win11/passt.pcap` through `network.passtArgs`.
- `qga.sock` is qemu-guest-agent (virtio-win guest tools, installed
  2026-12-06): Linux can run programs in Windows and read their output.

## The RTX 3060 has two owners

| VM state | driver on 09:00.0 | who uses the card |
| --- | --- | --- |
| off | `nvidia` (open module, compute only) | CUDA, local models, NVML |
| running | `vfio-pci` | Windows |

The audio function 09:00.1 stays on `vfio-pci` all the time. The host has no
use for it, and keeping it there keeps it away from PipeWire.

`nvidia_drm` and `nvidia_modeset` never load: modprobe runs `false` for them.
So the card has no `/dev/dri` node, and domicile cannot put a display on it.
`/run/opengl-driver` gets NVIDIA's CUDA and NVML libraries only, with no EGL,
GBM or Vulkan driver, so no desktop program opens `/dev/nvidia*` by probing
for GPUs.

`qemuvm prepare` moves 09:00.0 from `nvidia` to `vfio-pci` through
`driver_override`, and `release` moves it back. The unbind blocks while any
process holds `/dev/nvidia*`. So `prepare` first stops
`nvidia-compute.target` (every compute service is part of it), then refuses
to start the VM if anything still holds the card, and names the holders.
`release` starts the target again.

### Measured 2026-11-30

Driver 595.112.07, open module, kernel 7.3.4. Tested live, before a reboot,
with `virsh nodedev-detach` and `nodedev-reattach`, the calls a managed
hostdev makes. No VM start yet, and no boot with this config yet.

- A move between `nvidia` and `vfio-pci` takes 35–300 ms, both ways,
  with no error from the driver. Four moves in a row were clean.
- Persistence mode: without it, every client wakes the GPU to P0, 40–42 W.
  With it, P8 at about 7 W within 10 s, and the card's fans stop once it is
  below about 50 °C. A rebind turns it off, so a udev rule turns it on at
  every bind to `nvidia`. It does not block a detach.
- A process holding `/dev/nvidia*` is named by the `prepare` check
  (`fuser -v`). The card reads free again once it exits.
- One NVML init, read and shutdown costs about 18 ms.

Loading the module live needs `modprobe -d /run/current-system/kernel-modules`:
modprobe searches the booted system's tree, which gains the module only at
the next boot.

### Open: pyfan reading the card during a hand-over

pyfan opens NVML for each read and closes it (18 ms). If a read is running
when `prepare` checks for holders, the check refuses the VM start; starting
again works. To close the window, `prepare` writes a marker that stops new
reads and takes an exclusive `flock` that waits for a running one; pyfan
takes the same lock shared around each read. Not built: pyfan has no
service yet.

## Looking Glass

The guest's frames on a Linux window, as an option: the VM runs the same
without the client. `services.qemuvm.vms.win11.lookingGlass` (vfio.nix) adds
an IVSHMEM device on root port `pci.7`, backed by the kvmfr module's
`/dev/kvmfr0` (128 MiB: 2560x1440 HDR fits), owned by `lillecarl`.

Once in the guest, with the VM running (`pkgs.looking-glass-guest`: the
IVSHMEM driver and the host app, B7 like the client):

```sh
G=$(pynix build --impure --file . --attr shitbox.pkgs.looking-glass-guest --print-out-paths)
for f in ivshmem.inf ivshmem.cat ivshmem.sys looking-glass-host-setup.exe; do
  vmagent push $G/$f "C:\\looking-glass\\$f"
done
vmagent exec -- C:\\Windows\\System32\\pnputil.exe /add-driver C:\\looking-glass\\ivshmem.inf /install
vmagent exec -- C:\\looking-glass\\looking-glass-host-setup.exe /S
```

The host app runs as a service and needs a display on the card: the
monitor, or a dummy plug when the monitor shows Linux.

On Linux: `looking-glass-client app:shmFile=/dev/kvmfr0 spice:enable=no`.
Without SPICE the client only shows frames; input stays with the remapper.

## Windows side: not built yet

Recorded 2026-11-30 so it is not lost. The VM had not run for a long time
then: expect Windows, NVIDIA driver and virtio-win updates first.

### One agent in the guest, no decisions in it

A Python service in Windows, run at boot as SYSTEM. It reads and acts; it
decides nothing. pyfan on the host is the only controller.

- **Transport.** A virtio-serial port: a libvirt `<channel type='unix'>`,
  a socket on the host, `\\.\Global\<name>` in the guest. It does not need
  the VM's network. It needs the virtio-win serial driver.
- **Protocol.** JSON lines, anyio at both ends. Requests carry an id; the
  agent answers each one.
- **Packaging.** Nix cannot build the Windows side. Ship it as source with a
  lock file, run by a Python on the guest.

### GPU temperature and fan

| | call |
| --- | --- |
| temperature, fan RPM, power, clocks | NVML (`nvml.dll` ships with the driver), `nvidia-ml-py` |
| set fan duty | NvAPI, undocumented: `NvAPI_GPU_ClientFanCoolersSetControl` (id `0xA58971A5`), through `nvapi64.dll`'s `nvapi_QueryInterface` with ctypes |
| fan back to the driver | the same call with the control mode set to auto |

LibreHardwareMonitor uses these NvAPI calls
(`LibreHardwareMonitorLib/Hardware/Gpu/NvidiaGpu.cs`, `Interop/NvApi.cs`;
clone in `~/Code/LibreHardwareMonitor`). Test NVML's
`nvmlDeviceSetFanSpeed_v2` on Windows first: if it works there, both
systems use the same call.

On Linux the same work is NVML only: `nvmlDeviceSetFanSpeed_v2` and
`nvmlDeviceSetDefaultFanSpeed_v2`, driver 520 or later, root, no X.

**Fail safe.** If the host sends nothing for 10 s, the agent gives the fan
back to the driver's automatic mode. A held low duty on a GPU under full
game load is the worst case this design has. It also releases on exit.

### Benchmarks driven from Linux

Goal: change a QEMU or libvirt setting on the host, run the same benchmark in
the guest several times, and compare frame times and latency. The host runs
the loop; the guest only runs what it is told and returns the files.

- **Agent requests.** `run` a named benchmark profile, `fetch` its result
  files, `status`. Profiles are a fixed list in the guest's config, not free
  command lines. The host already owns the VM, so this is not about trust;
  a fixed list keeps runs repeatable.
- **What to measure in the guest.** PresentMon (frame times; its CSV has
  per-frame present intervals and latency estimates), a benchmark's own
  result file (Unigine Superposition, 3DMark, built-in game benchmarks),
  and DPC/ISR latency (LatencyMon or xperf), which is where a VM usually
  loses.
- **What to measure on the host.** `perf kvm stat` (VM exits), host CPU time
  per vCPU thread, and the libvirt XML and QEMU command line of the run, so
  every result names the configuration that made it.
- **Settings worth sweeping.** vCPU pinning and topology, `emulatorpin`,
  iothreads, hugepages, the Hyper-V enlightenments (`hyperv
  mode='passthrough'` is set now), timers, `kvm.halt_poll_ns`, the host's
  core isolation in the `started` hook, interrupt (MSI) settings in the
  guest, and the display path (Looking Glass against a direct monitor).
- **Method.** Several runs per setting, with a cool-down to a fixed GPU
  temperature between runs, so heat does not bias later runs. The fan agent
  above gives that temperature.

`qemu-guest-agent`'s `guest-exec` can run a program in the guest today, if
the guest has the agent, and `guest-file-read` returns files in base64
chunks. That is enough for a first test of the loop, before the own agent
exists.
