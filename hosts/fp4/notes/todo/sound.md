# Sound devices

Status: speakers working stereo (verified by ear 2026-10-06),
microphone blocked (no driver path, see below).

Upstream agrees, P (`reference/fairphone-fp4-
postmarketos-wiki.md`): speakers work though sometimes
missing after boot (known bug — send pmaports findings);
earpiece distorted; A2DP fine; HFP/HSP fully broken. Path:
CPU via quinary I2S to AW88264, CPU via SoundWire to
WCD9380; wiring table in the reference.

Missing after boot, root cause (2026-10-11): the ADSP's first boot
races in GLINK. Then one of two things happens:
- It asserts (`glink_channel_migration.c:747: Assertion
  open_ch_ctx->local_state == GLINK_LOCAL_CH_OPENING`). The kernel
  restarts it, the second boot announces APR, and the card comes up.
  Seen in autoreboot log 1791681785.
- It starts without crashing and announces nothing: no QRTR service
  on node 5, so no APR, no q6 modules, and LPI pinctrl stays
  deferred. Then no ALSA card exists.
The card's `-19` (`failed to instantiate card`) had a separate cause:
fdt-forward sorted the DTB nodes, so q6routing probed before q6asm and
528 routes failed. Fixed in mobile-nixos (fdt-forward keeps node
order). The silent-ADSP case recurs on unsorted-DTB boots too
(2026-10-11, mic generation): adsp=running, no QRTR services on node
5, LPI pinctrl deferred, no card. One `stop`/`start` of remoteproc0
brings it up. Still open; the fp4-healthcheck `adsp` and `sound`
checks catch it.

Silent ADSP, GLINK trace (2026-10-11, `trace_event=qcom_glink:*`): the
ADSP opens IPCRTR, sends one 52-byte packet (its QRTR HELLO) and waits.
On a good boot the kernel name service answers within 130 us from a
kworker; on a silent boot nothing answers, the ADSP never announces its
services, and only FastRPC traffic flows (hexagonrpcd). Kernel 0027
(open the IPCRTR channel only after the QRTR endpoint is registered)
did not fix it: the HELLO then arrives after the endpoint is ready and
still gets no answer, so it is lost between qrtr_endpoint_post() and
the name service. A reboot series with 0027 hung dark once at ~0.56 s,
before qrtr loads (cause unknown, not seen since).

FIXED by kernel 0028: with `trace_event=qcom_glink:*,:mod:qrtr` a silent
boot shows the HELLO delivered by GLINK but no qrtr_ns_message "hello
from 5". qcom_glink_create_ept() set ept.cb only after the open
handshake, and the rx path drops data while ept.cb is NULL. 0028 sets
up the endpoint before the open: 6 of 6 boots healthy afterwards.
Tracing stays in the kernel; add the trace_event= param to use it.

Speaker amplifier DSP path (2026-10-11, kernel 0029-0034): the AW88264
protection module (0x10013D01) runs on the ADSP only inside the OEM
topology 0x1000FF01. The kernel now registers the AW topologies
(bytes from Global_cal.acdb, in the DT) and starts QUINARY_MI2S_RX
with that topology; aw882xx reaches the module through q6afe. Proven
silently (amps Off, digital zeros): RX_SET_ENABLE 1, algorithm
version 0x00020100, VMAX_L 0xffab9d3c, aw882xx_rx_switch reads
Enable; the monitor's VMAX writes succeed. SET_TOPOLOGY needs a
DEREGISTER_TOPOLOGY first, as downstream does, or the first start
after an ADSP boot fails (ADSP_EBADPARAM). AFE_CMD_ADD_TOPOLOGIES is
not needed: AVCS registration is enough. (It works out-of-band once
the address carries the SMMU SID in bits 32+; without them the phone
reset.) Open: no ACDB tuning (RX_PARAMS) is loaded, so the module runs
its defaults. Mic A/B with aw882xx_rx_switch Enable/Disable
(2026-10-11, sink volume 0.32, scratchpad ab/): pink noise is the same
within 0.5 dB; a sustained 100 Hz-8 kHz sine sweep is 6-9 dB quieter
at 400 Hz-6.4 kHz with the module on, at source levels 16 dB apart, so
it is not a level limiter. The switch state persists across streams.
The user listened to the sweep and the pink noise (2026-10-11): sounds
good. ACDB tuning is shelved until a problem shows up in real use. TX (IV feedback) needs a
QUINARY_MI2S_TX DAI. alsactl stores aw882xx_rx_switch as Disable (a
read on an idle port fails) and restores it at boot while the port is
idle, which fails harmlessly. /sys/kernel/debug/q6afe/param probes modules:
`get <port> <module> <param> <size>`, `set ... <hex>`, `topo <hex>`.
The ADSP restart logs "lpass-rx-mclk already disabled" from
qcom_swrm_remove (since 0021, harmless so far).

Microphones (2026-10-11): kernel 0016 carries sm6350-mainline/linux
PR #11 (WCD9380 over SoundWire, sm8250 macro compatibles, q6afecc
clocks) with the FP4 bias routing. Measured with arecord on hw:0,1,
S16_LE: AMIC1, AMIC3 and AMIC5 respond to sound; AMIC2 and AMIC4 sit
at the noise floor (not wired). AMIC5 also reads full scale in
silence: open. UCM "Mic" (AMIC1 on both channels) comes from
sm6350-mainline/alsa-ucm-conf PR #2. S24_LE capture was full-scale
noise: q6asm sent the V2 encoder config, so the ADSP packed 24-bit
samples into 3 bytes; kernel 0019 uses the V4 block with 32-bit words.
Never verify audio by playing it: the speaker is loud and the user may
be asleep. Use ambient capture and ALSA state.

ADSP restart recovery (2026-10-11): with the mic path the card did not
come back after an ADSP restart, so every crash cost all audio until
reboot. Six kernel fixes, each found by the next failure:
0021 links the macros and LPI pinctrl to q6afecc (fw_devlink linked
them to the remoteproc), 0022 SoundWire IRQ trigger from DT ("irq:
type mismatch" on re-probe), 0024/0025 runtime PM disable on unbind
and a stale runtime PM error before the wake IRQ, 0026 WCD938x reset
when its peripherals go ("Initialization not complete"). Test:
`echo stop > /sys/class/remoteproc/remoteproc0/state; sleep 2; echo
start > ...`: the card is back after 2 s and PipeWire records again.
The routine trigger (suspend crashed the ADSP) is fixed by 0023, see
todo/suspend.md.

Pro Audio profile (user report 2026-10-11): it shows outputs aux0-7,
and they seem to drive different speakers or add processing. Pro Audio
opens the raw q6asm front end at its maximum of 8 channels, bypassing
UCM. The ADSP then maps 8 channels onto the 2-channel QUIN MI2S port,
so each aux channel lands wherever its channel map sends it. The UCM
"Speaker" (HiFi) profile is the intended path. Open: hide Pro Audio,
or give it a sane 2-channel map. `hardware.alsa.enablePersistence`
sets the speaker route before any PCM opens.

No audio devices in Plasma. Known kernel-side evidence:

- `MultiMedia1: ASoC: no backend DAIs enabled for MultiMedia1,
  possibly missing ALSA mixer-based routing or UCM profile`.
- `aw882xx_smartpa` probes (chip detected) but `aw882xx_monitor.bin`
  failed to load at least once; the file does ship in the firmware
  package now, needs re-verification.
- Audio runs through the ADSP (`q6afe` errors `cmd = 0x100f6
  returned error = 0x1` seen during bringup).

The 2026-10-10 verdict that the mic needed a new LPASS clock driver
was wrong: the ADSP route takes the macro clocks from q6afecc, and
lagoon matches sm8250's macro bases and soundwire-v1.5.1.

Speaker path, proven 2026-10-06 ( adb shell, then ears):

- UCM vendored from Nura into `devices/fairphone-fp4/ucm/`,
  matched via `conf.d/sm7225/Fairphone 4.conf`. (Note: it must be
  copied under exact filenames — `${./ucm/...}` store names carry
  a hash prefix — and `${...}` interpolates even in Nix comments.)
- `aw882xx_monitor.bin` (+ spk reg L/R) installed at the firmware
  root: the driver requests bare names, the `postmarketos/` copies
  alone never load. Monitor now loads (size 276).
- `ALSA_CONFIG_UCM2=/run/current-system/sw/share/alsa/ucm2` in the
  session env (alsa-lib's compiled-in ucm2 dir misses the merged
  tree; without it, empty card list + Dummy Output). Real sink
  `Built-in Audio Pro` appears after restart.
- Frontend is S32_LE-only (S16 → EINVAL); PipeWire resamples fine.
- `q6afe 0x100f6` errors are benign (LPASS devote request the ADSP
  rejects; probe continues).

Server side settled 2026-10-06 (read-only adb): PipeWire
1.6.7 + WirePlumber + pipewire-pulse already run as user
services — `plasma-mobile.nix:161` enables PipeWire and
disables PulseAudio by default, and `quirks/audio.nix:26-35`
points both stacks at the board UCM2. ALSA card `sm7225 -
Fairphone 4` is enumerated. So PipeWire is not the question;
the ADSP path above is. Note for later: `callaudiod` speaks
PulseAudio protocol, which pipewire-pulse provides — no
server switch needed for calls.
