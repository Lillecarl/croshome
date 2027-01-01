# fp4: mic cleaning that runs only while something records (croshome#79)

Status: design, not built. `PW` is PipeWire 1.6.7 and `WP` is WirePlumber
0.5.21, the versions fp4 builds and runs (`fp4.pkgs.pipewire.src`, not
`/etc/nixpkgs`, which has 1.6.11). imsd is c3b7d01, unpatched line numbers.

exists: `hosts/fp4/echo-cancel-reference.lua` (ca67de8c), a WP script that
links the echo reference while something records. Not in Nix yet. This
design reuses it with changes (see "Script").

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
that names the raw mic does not move (`get-filter-from-target.lua:65-76`),
so it must not start the canceller (T13).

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
no counted link for 250 ms.

Stop (recorder gone, or a reference link lost): first set
`filter.smart.disabled` to `true`, so WP moves the stream back to the raw
mic (`rescan.lua:203-217`); then destroy the reference links. Watchdog:
filter enabled and no `active` reference link for 250 ms -> disable. So
each failure ends on the raw mic, never on silence (finding 5). If the
script does not load, the node property keeps the filter disabled.

Which sink: the ALSA sink (`device.api = alsa`, no `node.link-group`), not
`default.audio.sink`. The role loopback sinks (`wireplumber-media-roles.conf`)
are `Audio/Sink` with a link group but not smart filters, so WP can pick
one as default (`find-best-default-node.lua:58-64`), for example while a
profile switch removes the ALSA sink. A loopback monitor carries one role.

Channels: monitor FL and FR into the MONO reference sum (the port mixer
adds, `spa/plugins/audiomixer/mix-ops-c.c:47`): +6 dB for a centred signal.
Options: a stereo reference, `sink.props."audio.position" = [ FL FR ]`
(`module-echo-cancel.c:1459-1468,1533-1538`; `aec-webrtc.cpp:179`), or FL
only if the speaker is dual mono. T3 and T5 choose.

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

New `hosts/fp4/mic-cleaning.nix`, imported from `default.nix`:

```nix
services.pipewire.extraConfig.pipewire."60-mic-cleaning"."context.modules" = [{
  name = "libpipewire-module-echo-cancel";
  flags = [ "nofail" ];                              # conf.c:600-610,823-834
  args = {
    "monitor.mode" = true; "audio.channels" = 1; "audio.position" = [ "MONO" ];
    "capture.props"."node.name" = "mic-clean.capture";
    "source.props" = {
      "node.name" = "mic-clean.source";
      "filter.smart" = true;
      "filter.smart.name" = "mic-clean";
      "filter.smart.disabled" = true;                # the script enables it
    };
    "sink.props"."node.name" = "mic-clean.reference";
    "sink.props"."node.autoconnect" = false;
  };
}];
```

The script goes in through `wireplumber.extraScripts`.
`wireplumber-mic-cleaning.conf` (in `configPackages`) loads it with
`arguments = { source, reference }`, under a virtual component that
`wants` it, not `requires`: if the script fails, WP still runs.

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
  `mic-clean.*` stays unlinked.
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

## Open questions

1. 48 kHz or 16 kHz; AEC3 or `mobile_mode`; stereo or one-channel
   reference: after T3, T5.
2. Is fp4 volume hardware or software? The monitor is taken before
   software volume unless the sink sets `monitor.channel-volumes = true`.
3. Chromium runs its own WebRTC echo cancel too. Keep both? (after T14)
