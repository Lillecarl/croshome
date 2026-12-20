# System suspend

Status: s2idle runs. PowerDevil suspends after about 16 minutes idle.
With USB connected, dwc3 aborts it at once ("port-1 HS-PHY not in L2").
Real suspend with USB disconnected, and wakeup, are untested.

## Fixed: every suspend crashed the ADSP (2026-10-11)

Each suspend restarted the ADSP:

    PDM: service 'sensor_process' crash: 'EX:sensor_process:0x1:frpc_dsp:0xc6:PC=0xb2038e5c:LR=0'

Cause: the freezer interrupts hexagonrpcd inside its FastRPC invoke
ioctl (adsp_listener_next2). The syscall restarts after the thaw, and
mainline fastrpc sends the message to the DSP a second time, so the
listener answers one request twice. Kernel 0023 resumes the interrupted
context instead, as downstream adsprpc does.

Reproduce without suspend: `systemctl freeze
hexagonrpcd-adsp-sensorspd; sleep 3; systemctl thaw ...`. Before 0023
this crashed the ADSP every time; after it, four cycles were clean, and
`echo freezer > /sys/power/pm_test; echo mem > /sys/power/state` (a
real suspend freeze without device suspend) too.

## Fixed: sensors after an ADSP restart (2026-10-11)

iio-sensor-proxy segfaulted on every ADSP restart and stayed failed, so
rotation was gone until reboot. Two libssc bugs, both still in upstream
main (v0.4.4), patched in `patches/`: a use-after-free of the GError
in sensor_open/close_ready, and open/close callbacks that return FALSE
without an error (callers then read error->message from NULL). Now the
daemon logs "QRTR node was removed from the bus", exits, and comes back
when the sensors do. Not reported upstream yet.

## Open

- The ADSP often comes up silent on first boot (no QRTR services on
  node 5, no IPCRTR traffic); one remoteproc stop/start fixes it. See
  todo/sound.md. Next time it happens, save `ls /sys/bus/rpmsg/devices`
  and the glink lines from dmesg; a healthy boot lists IPCRTR,
  apr_audio_svc and fastrpcglink-apps-dsp under 3000000.remoteproc.
- Test a real suspend with USB unplugged: power draw, wakeup by power
  key, modem and wifi after resume. Arm fp4-autoreboot first.
