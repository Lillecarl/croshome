# The gaming VM on shitbox

Read this when the work touches `hosts/shitbox/vfio.nix`, the RTX 3060, or the
Windows guest `win11-4`. The fan side lives in `pkgs/pyfan/README.md`.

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

The hand-over is libvirt's: both hostdevs are `managed='yes'`, so libvirt
unbinds `nvidia` and binds `vfio-pci` at VM start, and reverses it after the
VM stops. The unbind blocks while any process holds `/dev/nvidia*`. The
`prepare` hook therefore stops `nvidia-compute.target` (every compute service
is part of it), then refuses to start the VM if anything still holds the
card, and names the holders. The `release` hook starts the target again.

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
