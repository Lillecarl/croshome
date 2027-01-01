# fp4: mic cleaning that runs only while something records (croshome#79)

Status: built and measured on fp4 (builds 152-164, "Results"). `PW` is
PipeWire 1.6.7 and `WP` is WirePlumber 0.5.21, the versions fp4 builds and
runs (`fp4.pkgs.pipewire.src`, not `/etc/nixpkgs`, which has 1.6.11). imsd
is c3b7d01, unpatched line numbers.

exists: `hosts/fp4/echo-cancel-reference.lua` (ca67de8c), a WP script that
linked the echo reference while something records. This design reuses it
with changes (see "Script"); `./mic-cleaning.nix` loads it.

Constraint (#21, measured on fp4): a permanent link from the mic side into
an echo canceller kept the mic PCM running whenever anything played.
RNNoise cost about 60 % of one core while recording.

## What the sources say

1. **WP links an enabled smart filter always, a disabled one never.** The
   premise in #79 (linked on demand) is wrong. Rescans link an enabled
   filter with no check for clients (`WP scripts/linking/rescan.lua:21-43,
   165-188`, `find-filter-target.lua:14-32`), and unlink a disabled one
   (`rescan.lua:203-217`); streams skip it (`lib/filter-utils.lua:482-528`).
   A `filters` metadata change triggers a rescan (`rescan.lua:236-239`).
2. WP never picks a smart filter as default
   (`default-nodes/find-best-default-node.lua:58-64`).
3. **Why #21 happened.** The canceller's nodes share `node.group` and
   `node.link-group` (`PW module-echo-cancel.c:1352-1355,1417-1418`).
   `collect_nodes` puts all nodes reached by links or groups under one
   driver (`context.c:1080-1184`). Drivers sort by `priority.driver`
   (`impl-node.c:777-795`): the mic (1728) before the speaker (1009, live
   `pw-dump`). The mic drives, and `driver->runnable |= n->runnable` starts
   it (`context.c:1217`). `run_nodes` spreads `runnable` over links and
   groups with no passive check (`context.c:999-1067`).
4. **What makes a recorder count.** Only a non-passive link to an active
   peer makes the peer runnable (`context.c:1126,1134-1135,1147,1155-1156`).
   PipeWire marks a computed passive link `link.passive = true`
   (`impl-link.c:1545-1552`). pipewire-pulse peak meters
   (`DONT_INHIBIT_AUTO_SUSPEND`) are passive (`pulse-server.c:2119-2120`).
   A corked pulse stream is inactive (`pulse/stream.c:231-243`); a link to an
   inactive node is not prepared (`impl-link.c:983-984`). A link becomes
   `active` only when both nodes are runnable (`impl-link.c:797-799`).
5. **The canceller needs its reference in the same cycle.** `process()`
   runs only when capture and reference ran in the same graph cycle
   (`module-echo-cancel.c:577-583,982-988`). `sink_process` returns when it
   gets no buffer (934-937). Prediction: an enabled filter with no linked
   reference gives a silent source. T4 checks it.

**Invariant:** while no counted recorder exists, the filter is disabled, so
no link and no group joins the mic to the canceller or the speaker.

## Chosen mechanism

- `module-echo-cancel` (webrtc) in `monitor.mode`: the reference is a
  capture stream with `node.autoconnect = false`, so no playback passes the
  canceller and WP never links it (`rescan.lua:177-181`; `stream.c:2085-2087`).
  Capture and reference are passive by default (`module-echo-cancel.c:
  1384-1385,1408-1414`).
- The cleaned source is a targetless smart filter, disabled by its node
  property. Enabled, it follows the default source and takes streams with
  no defined target (`get-filter-from-target.lua:64-77`).
- Noise suppression: webrtc's, on by default at level high
  (`aec-webrtc.cpp:109,187-188`). RNNoise only if T5 needs it.

## Interlocks (the script)

A **counted recorder** is a link in state `active`, not `link.passive`,
from the raw default source or from `mic-clean.source`, to a stream node
with no defined target (`target.object`/`node.target` in its properties or
in the `default` metadata, `find-defined-target.lua:9-10,45-62`). A stream
that names the raw mic does not start the canceller (T13). But while
another recorder has it enabled, WP also moves a stream that names the
default mic onto the filter (`get-filter-from-target.lua:66-71`): it gets
the cleaned mic then.

Start, in this order:

1. Link the monitor ports of the ALSA sink to `mic-clean.reference`.
2. When those links reach `paused` (negotiated), set
   `filter.smart.disabled` to `false`. They cannot be `active` yet: the
   canceller group is not runnable while disabled (finding 4). WP rescans
   and moves the stream to `mic-clean.source` once (`prepare-link.lua:46-64`).
   The non-passive source link makes the group and, through the reference,
   the speaker runnable (`context.c:999-1067`); the links go `active`.

The move removes the old link before it makes the new one. So the script
tracks the stream node: it stays counted until the node goes away or has
no counted link for 1 s (`HOLD_MS`).

Stop (recorder gone, or a reference link lost): first set
`filter.smart.disabled` to `true`, so WP moves the stream back to the raw
mic (`rescan.lua:203-217`). The script waits in a STOPPING phase until no
recorder reads from the filter, or 1 s, then destroys the reference links.
Watchdog: filter enabled, a counted link, and no `active` reference link
for 250 ms -> disable. A failure also starts a 5 s cooldown with no new
start. A Lua error in the update ends the same way (`pcall`): disable,
drop the reference, cooldown. So each failure ends on the raw mic, never on
silence (finding 5). If the script does not load, the node property keeps
the filter disabled.

Which sink: the ALSA sink (`device.api = alsa`, no `node.link-group`), not
`default.audio.sink`. `device.api` on a node is an info property, so the
WP `Constraint` needs `type = "pw"`; without it no node matches. The role loopback sinks (`wireplumber-media-roles.conf`)
are `Audio/Sink` with a link group but not smart filters, so WP can pick
one as default (`find-best-default-node.lua:58-64`), for example while a
profile switch removes the ALSA sink. A loopback monitor carries one role.

Channels: monitor FL and FR into the MONO reference sum (the port mixer
adds, `spa/plugins/audiomixer/mix-ops-c.c:47`): +6 dB for a centred signal.
The MONO reference meets T5, so the stereo reference
(`sink.props."audio.position" = [ FL FR ]`) stays untested. The speaker's
volume is software and the monitor taps before it (`monitorVolumes` 1.0),
so a volume change moves the echo, not the reference. AEC3 follows it: T5
with 0.1 -> 0.6 before each phrase still drops 9-32 dB.

## Script: changes to `echo-cancel-reference.lua`

- Drop the private `made` table. Derive state from the links object
  manager: links whose input node is the reference.
- Destroy links by global id. `request_destroy` before BOUND does nothing
  (`WP lib/wp/global-proxy.c:376`), so the BOUND callback checks whether the
  link is still wanted and destroys it if not (T1d).
- Replace `recorded()` (any link out of the source) with the counted
  recorder test above, and the fixed `config.sink` with the ALSA sink rule.
- Own the key in the `filters` metadata (on fp4 per `pw-metadata -l`;
  `pw-dump` omits it while empty). Set it again on each `node-added` of
  `mic-clean.source`: the key uses the bound id, and ids are reused. The
  value is a JSON boolean (`filter-utils.lua:65-76`).
- Add the two ordered sequences and the watchdog. Default names
  `mic-clean.source` and `mic-clean.reference`.

## Config

`./mic-cleaning.nix`, imported from `default.nix`, loads
`module-echo-cancel` with `nofail` (`conf.c:600-610,823-834`), `monitor.mode`,
one MONO channel, the three node names, the source as a disabled smart
filter, and the reference with `node.autoconnect = false`.

**Quantum.** webrtc works in 480-frame blocks (`aec.latency` 480/48000).
The module runs one block per graph cycle (`process()`), and it sizes the
block from `node.latency`, rounding by a factor but keeping the requested
numerator (`module-echo-cancel.c:1580-1592`: 1024 gives a 960 block at
latency 1024). With a quantum that is not a multiple of the block, the
capture ring grows each cycle, and `process()` drops a whole block of mic
(320-329) and the trim drops the matching reference (362-373). At quantum
1024 that is 20 ms every 320 ms: the source's `pw-top` ERR count rose 3/s,
and the echo after each seam stayed (T5: 3-24 dB). A quantum of 960 fixes
it (T5 median 20 dB, build 158), but the graph rounds every `node.latency`
to a power of two (`clock.power-of-two-quantum`, `context.c:1756`), so only
`node.force-quantum` gets 960. User chose the correct route over that
workaround (2027-01-01): `patches/pipewire-echo-cancel-every-block.patch`
makes `process()` run every full block each cycle in monitor mode, and drop
only a backlog beyond one block plus the last capture buffer. The output
side needed a change too: the source's peer takes one buffer per cycle, so
960-frame buffers (and two in a two-block cycle) filled its queue, and the
recording got a quantum of silence every 16 cycles (build 161-163, seen in
the module's debug log as "out of source buffers"). The source now gets
one buffer of the capture size per graph cycle, with one block of slack in
the output ring. The daemon's PipeWire takes the patch, as for the portal
patch; `node.latency` stays 1024/48000. Checked at quantum 1024 and 512.

**WP config.** The script goes in through `wireplumber.extraScripts`.
`wireplumber-mic-cleaning.conf` (in `configPackages`) loads it with
`arguments = { source, reference }`, under a virtual component that
`wants` it, not `requires`: if the script fails, WP still runs. The
virtual component is needed: WP loads an optional component only when a
required one wants it (`internal-comp-loader.c:532-546`). The file is
hand-written SPA-JSON, not Nix-generated JSON: WP 0.5.21 keeps the quotes
of a JSON-quoted `wants` entry (`internal-comp-loader.c:214-233`), finds no
provider for `"custom.mic-cleaning"` with quotes, and then loads no policy
at all (build 153: no audio for 3 min).

## Calls (imsd)

imsd-media starts `pw-record` with no target (`media.cpp:476-480`), so
calls are cleaned with no imsd change. Call mute is imsd `SetMuted`
(`imsd-set-muted.patch`): it zeroes samples after `pw-record`.

A profile switch (answer, speaker toggle) removes the mic. With no default
source, `get-filter-from-target.lua:32` returns early and `prepare-link.lua`
unlinks `pw-record`, which waits with no data (46-64,99-117). imsd's mic
thread blocks with `micOn` true, so the main loop sends no silence either
(`media.cpp:917-927,1191`): no uplink RTP until the relink. This exists
today; the filter adds its start sequence to the gap. T10 measures it.

## Side effects while recording

- **Speaker PCM runs**: `run_nodes` follows the reference link into the
  sink (`context.c:1016-1029`). T2.
- **Music changes driver**: the mic (1728) drives the joined cluster, so
  each record start and stop moves playback: a click or xrun? T12.

## Test plan (ssh, `XDG_RUNTIME_DIR=/run/user/1000`)

`node.pause-on-idle` is false on the ALSA nodes (live `pw-dump`), so read
`/proc/asound/F4/pcm1c/sub0/status` too, 10 s after each relink.

- **T0 idle.** No link touches `mic-clean.*`; PCM `closed`.
- **T1 the #21 bug.** (a) Script off; enable the filter, `pw-link` the
  monitor to the reference, `pw-play` a tone, nothing records. Mic state and
  PCM every 0.5 s: expect `running`. (b) Script on: `suspended`, `closed`.
- **T1c** During playback, a pulse peak meter and a corked recorder on the
  default source: mic suspended, PCM `closed`.
- **T1d** 100 cycles of `timeout 0.1 pw-record`, then play: no reference link.
- **T2 record**, with music and with nothing playing, 30 s: app on
  `mic-clean.source`, reference links `active`; note `pcm0p`. After stop:
  filter disabled, links gone in 1 s, mic suspends.
- **T3 CPU** (no webrtc figure yet). T2 with filter off, on,
  `webrtc.mobile_mode`, `audio.rate = 16000` (imsd's AMR-WB rate), stereo
  reference: `utime + stime` over 30 s, and which core (2 A77, 6 A55) runs
  the data thread. 10 min idle before and after deploy: equal CPU time.
- **T4 no reference.** Script stopped; enable by hand, no reference link:
  expect silence (finding 5).
- **T5 echo.** Record the raw mic (`--target`) and the default source at
  once while `pw-play` plays the call-test phrase; compare the phrase RMS.
  Speaker and Earpiece. Speech: NS removes a steady tone.
- **T6 switch.** `pw-record` across Speaker -> Earpiece -> Speaker: gap.
- **T7 call.** `fp4.py call-test`, filter off, then on: the phrase should
  drop on the FP4 channel. call-test needs a mode that reports the drop.
- **T8 fail-open.** Module absent (`nofail`); script absent: `pw-record`
  gets the raw mic both times.
- **T9 script faults.** Wrong reference name; injected Lua error; reference
  link destroyed repeatedly while recording: raw mic within 250 ms.
- **T10 real call.** imsd call, earpiece -> speaker -> earpiece: longest
  RTP gap, longest all-zero uplink run, AEC re-convergence time.
- **T11 WP restart** while recording: never silent; no leftover link.
- **T12 driver change.** Music playing, record start/stop 20 times:
  `pw-top` ERR count; listen for clicks.
- **T13 named target.** `pw-record --target` the raw mic, music playing:
  the filter stays disabled and `mic-clean.*` unlinked.
- **T14 Chromium** through pipewire-pulse lands on `mic-clean.source`.
- **T15 Bluetooth sink + phone mic**: filter stays disabled, raw mic.
- Double talk and a BT headset need a person: `needs-hands`.

## Rejected alternatives

- **AEC inside imsd-media**: exact downlink reference at 16 kHz mono, no
  speaker PCM run, no driver merge. Costs a C++ patch on imsd; calls only.
- **Autoconnected reference**: WP would link it to the default sink
  permanently (`node.autoconnect`, `rescan.lua:177-181`; capture-sink
  direction, `lib/common-utils.lua:37-46`): the #21 bug.
- **pipewire-pulse `module-echo-cancel`**: loads the same PW module
  (`module-protocol-pulse/modules/module-echo-cancel.c:119`); no gating.
- **Always-on chain** (`hosts/shitbox/audio.nix`) or **a smart filter on
  the sink side** (#79's idea): the canceller runs during all playback and
  starts the mic (finding 3). A lower mic `priority.driver` (#21 option 3)
  rests on scheduler details (`context.c:1194-1202`).

## Decisions (User, 2027-01-01)

- The speaker PCM runs while something records: accepted.
- Pass limits: T3 at most 15 % of one core; T5 and T7 an echo drop of at
  least 10 dB. If 48 kHz misses the CPU limit, try 16 kHz or `mobile_mode`.
- Uplink gap at a profile switch: T10 measures it. Under about 300 ms is
  accepted; longer gets an imsd issue (send silence while `pw-record`
  gives no data).
- Bluetooth output: the filter stays disabled and apps get the raw mic.
  The script enables the filter only while the default sink is the ALSA
  sink (T15).

## Results (fp4, 2027-01-01, builds 164-165 unless named)

Raw numbers: croshome#79. "Drop" is phrase RMS, filter off minus on.

| test | result |
| --- | --- |
| T0, T1a/b, T2 (b156) | idle: no link, PCM closed; manual wiring reproduces #21; the script keeps the mic closed; streams move in under 2 s |
| T1c, T1d | passive recorder: mic closed; 100 short recorders: no reference left |
| T3 | filter 3.7 % of one core (raw 0.3 %, idle 0); with playback 5.9 % (b158) |
| T4 | enabled, no reference: peak -55 dBFS, not exact zeros |
| T5 | drops 11-38 dB, median about 25; first phrase after a start 11-21 dB |
| T6 | 21.65 s of 22 recorded across Speaker -> Earpiece -> Speaker, no hole (raw 21.21 s) |
| T7 | call-test, 6 calls: 31, 21, 25, 9, 14, 7 dB (filter-off calls 267-282); the speaker reference was active across each phrase. Open: the first phrase after a switch to speaker |
| T8 | script off: raw mic. Module absent: not runnable, PipeWire refuses a client's destroy |
| T9 | wrong reference name: raw mic; Lua error: raw mic, retry every 5 s; reference destroyed: raw in 0.1-0.3 s |
| T10 | uplink RTP gap at a switch: 766/715 ms filter off, 840/527 ms on (b160): imsd, croshome#80 |
| T11 | WP restart: about 3 s with no data (WP's own links go), no link left |
| T12 | 20 record cycles with music: speaker ERR 0 |
| T13 | named target: filter stays disabled |
| T14 | stand-in `parec`: no device -> filter; `-d @DEFAULT_SOURCE@` -> raw mic |
| T15 | stand-in null sink with `device.api = bluez5`: filter stays disabled |

Rejected by measurement: `webrtc.mobile_mode` (T5 settled at 8 dB);
`webrtc.extended_filter` and `delay_agnostic` do not exist in webrtc 2.x.

## Open questions

1. T7 varies from 7 to 31 dB per call, while T5 stays at 18-38 dB. The
   call-test phrase is the first sound after a switch to speaker, and
   webrtc keeps one canceller state across recordings and routes (no
   activate hook in `aec-webrtc.cpp`). To try: more calls per build, a
   phrase 5 s after the switch, a canceller reset when the reference
   sink changes.
2. Chromium runs its own WebRTC echo cancel too. Keep both? Chromium
   connects its default device with no name, so it gets the filter.
3. Real Bluetooth output and double talk need a person (`needs-hands`).
