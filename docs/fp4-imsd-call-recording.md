# fp4: imsd call recording

Design for recording a VoLTE call on the FP4 (domicile-svelte#163). User
asked for a record button "sooner than later" (2026-12-31). The shell's
Phone app calls imsd; imsd and imsd-media write the file. Patch:
`hosts/fp4/imsd/imsd-set-recording.patch`, applied after
`imsd-set-muted.patch`, whose shape it copies.

## Interface

On `net.catcrafts.IMS1`, `/net/catcrafts/IMS1`:

- `SetRecording(s callUni, b recording) -> ()`. Gated like `HangUp`
  (imsd's Voice polkit action). `net.catcrafts.IMS1.Error.NoSuchCall` for
  an id not in `GetCalls`, or a terminated one.
- `GetCalls`: each entry gains `"recording" b`.
- Signal `CallRecordingChanged(s callUni, b recording)`, on each change
  only. It goes `false` by itself when recording fails.
- Allowed before the answer: the state belongs to the call, and the leg
  starts recording when it comes up, as mute does. A call that ends
  unanswered never has a leg, so it leaves no file.
- `true` is reported when imsd takes the request, not when the file is
  open. A failure flips it to `false` within about a second of the
  engine's next tick (F3).
- A locked desk may stop a recording, not start one: the lock rule
  (`hosts/fp4/domicile-lock.rules`) allows `SetRecording` only with
  `false`. imsd itself does not tell the two apart.

## The file

`~/Recordings/Calls/<YYYYMMDD-HHMMSS>-<number>.wav` in the session user's
home. The time is when imsd took `SetRecording(true)`, local time; a
press while the phone rings stamps the ring. `<number>` keeps a
leading `+` and digits, at most 32 characters; nothing left gives
`unknown`. WAV, 16-bit PCM, two channels at the codec's rate (8000 Hz
AMR and G.711, 16000 Hz AMR-WB), 230 MB an hour at 16 kHz:

- channel 0: the user's microphone after mute and gain. While one of our
  own DTMF events takes a slot, the slot's microphone audio is recorded,
  not the tone;
- channel 1: the far end as played: decoded audio, comfort noise and the
  tones rendered from their DTMF events.

A recording stops by itself below 500 MB free on the home's file system
(F6) and after 12 hours, inside the WAV format's 4 GiB limit (F19). Each
new leg, and each `true` after a `false`, starts a new file.

## What exists

- `PCM_DUMP=1` (media.cpp) writes the decoded downlink, mono, as root, in
  imsd's own directory. It is a test seam and stays. Channel 1 taps the
  same point in `writePcm`.
- `SpawnPw` (media.cpp) forks, takes the session's groups, gid and uid,
  and execs pw-record or pw-play. The patch splits it into `SpawnAsSession`
  (argv, absolute path, stdio, credentials) and the pw argv on top.
- `playq` (media.cpp) is a bounded queue that drops the oldest item. The
  recorder's queues follow its pattern but hold samples, not packets,
  because `writePcm` takes spans of any length.
- The pw-play stop at the end of imsd-media: close, reap, then kill.
- The control pipe (imsd -> imsd-media stdin) carries `record` lines.
  Nothing runs from imsd-media back to imsd: the status pipe is new.
- No WAV writer exists in the tree.

## Ways considered

1. **imsd-media writes the file as root.** Refused: root creating a file
   in a user's home follows a symlink the user planted (locktrust).
2. **A helper as the session user writes the file (chosen).** imsd-media
   pipes interleaved stereo PCM to itself in a second mode,
   `imsd-media --record <name> <rate>`, started as the session user. The
   package gains no binary. As the user, the helper cannot be misled into
   writing anywhere the user cannot.
3. **pw-record as the session user taps PipeWire.** Refused: channel 0 is
   muted and amplified (`GAIN`) inside imsd-media, after pw-record, and
   pw-record already dies when the shell switches the card profile.
4. **sox or ffmpeg as the helper.** Refused: something must still create
   the directory and a name that overwrites nothing, and either adds a
   large closure to replace about 40 lines.
5. **One kernel pipe per channel to the helper, which interleaves.**
   Refused for now: the helper would need the clock and the gap logic
   below, and `EAGAIN` drops the newest audio rather than the oldest.

## Who owns what

| Piece | Owner | Notes |
| --- | --- | --- |
| `recording_`, `recGen_` per call | engine thread (`CallMachine`) | `recGen_` counts each change |
| `CallInfo.recording` | D-Bus main loop | set from engine events |
| Wanted state (generation, name or off) | control thread writes, writer reads | a mutex; the latest line wins |
| Recorder: queues, helper pid, pipe fd | `main()` scope of imsd-media | outlives the control thread |
| Writer thread | Recorder | starts, stops and reaps the helper |
| `mine` queue | mic thread pushes, writer pops | samples |
| `theirs` queue | play thread pushes in `writePcm`, writer pops | samples |
| Status pipe (imsd-media `STATUS_FD` -> imsd) | imsd engine thread reads | non-blocking, each loop tick |
| The file | the helper process | session user |

## Lines between imsd and imsd-media

- Control, imsd to imsd-media: `record <gen> <name>` and `record <gen> off`.
- Status, imsd-media to imsd: `record <gen> off <reason>`, only when
  recording ends by itself. Reasons: `no-session`, `open` (the helper could
  not create the file), `space`, `limit`, `write` (the helper failed to
  write), `stalled`, `exited`.
- The engine ignores a status whose generation is not its current one, so
  a late line from an earlier helper changes nothing (F7).
- imsd passes `STATUS_FD=3` and, for a leg that starts with recording on,
  `RECORD=<gen> <name>`. imsd-media sets close-on-exec on `STATUS_FD` at
  once, so no helper inherits it. With no `STATUS_FD`, imsd-media writes
  no status.
- A `record` start line imsd cannot write (`EAGAIN`, `EPIPE`) ends the
  recording at once (`control`), with a log line and a signal. An unsent
  stop changes nothing in imsd: a broken pipe means the leg is ending, and
  imsd-media stops at its control EOF.

## The writer

One writer thread runs on its own 20 ms steady clock. The control thread
only stores the latest wanted state, so it never waits and `mute` is never
delayed (F10). Each tick the writer:

1. Starts or stops the helper when the wanted generation changed. With no
   session it starts nothing and reports `no-session` (F8).
2. Pulls one frame from each queue. A queue gives out nothing until it
   holds 40 ms, and again after it ran dry, so the writer's tick and the
   producer's never meet sample by sample; what it lacks is zeros. A push
   that takes a queue past 120 ms cuts it back to 40 ms, oldest first: the
   play thread's prime frames and catch-up fill cover slots already
   written as zeros, so they must not push channel 1 later (F11). A
   channel is never more than 120 ms behind the other.
3. Writes the stereo frame, at most 1280 bytes, to the non-blocking pipe.
   Under `PIPE_BUF` (4096) a write is whole or fails with `EAGAIN`.
   `EAGAIN` drops the frame and counts it. Refused writes for two seconds
   by the clock (not by ticks, which catch up back to back after a
   scheduling gap) kill the helper and report `stalled` at once (F12, F24).
   `EPIPE` reports the helper's exit.
4. Reaps a helper that is stopping with `WNOHANG`, sends `SIGKILL` after
   2 s, and keeps polling with `WNOHANG` until the pid is reaped. It never
   blocks and never signals a reaped pid (F13).

The pipe keeps the kernel's 64 KiB: 1 s at 16 kHz, 2 s at 8 kHz. A stopped
helper is reported after the pipe fills plus 2 s, so 3 to 4 s (F23). The
writer is stopped after the mic and play threads are joined. End of input
on the control pipe means off: imsd is gone or stopping the leg (F14).

## The helper

`SpawnAsSession` starts it with the absolute path of imsd-media, resolved
before the fork. In the child: stdin is the pipe, stdout and stderr are
`/dev/null`, and `close_range(3, ~0U, 0)` closes every other descriptor
(F9). It refuses to run as uid 0.

It creates `~/Recordings` and `~/Recordings/Calls` with mode 0700 when
missing. It checks the free space (`statvfs`), then opens the file with
`O_WRONLY|O_CREAT|O_EXCL|O_NOFOLLOW|O_CLOEXEC`, mode 0600. On `EEXIST` it
tries `-2` to `-9`. It writes the 44-byte header, then the data. Each
second of audio it rewrites the two size fields with `pwrite` and checks
the free space again. It ends with a distinct exit code for each failure
(`open`, `space`, `limit`, `write`), which imsd-media maps to the reason.
Its reasons never reach the journal as its own text: a session-user
process must not write lines under `imsd.service` (F9).

## Waits

| Wait | Ends it | When the other side dies or hangs | Limit |
| --- | --- | --- | --- |
| Producer push (mic, play thread) | mutex held for one copy | the writer never holds it across I/O | none needed |
| Control thread stores the wanted state | mutex held for one copy | the writer acts on it at its next tick | none needed |
| Writer tick | stop flag | the queues zero-fill | 20 ms |
| Writer `write()` to the helper | non-blocking | full pipe: `EAGAIN`; 2 s of it kills the helper; dead helper: `EPIPE` | never waits |
| Helper exit after stop | the helper sees EOF, finishes the header, exits | `WNOHANG` each tick, `SIGKILL` at 2 s, then `WNOHANG` until reaped | 2 s to the kill; a helper in D state stays a zombie-to-be, polled, never waited on |
| Helper `write()` to disk | the kernel | a slow disk fills the pipe; the writer drops, then reports `stalled` | pipe fill (1-2 s) plus 2 s |
| imsd reads the status pipe | non-blocking read each loop tick | EOF when the leg ends | the loop tick, 0.3 s; longer while imsd's `StopMedia` runs (up to 10 s) |
| imsd writes `record` to the control pipe | non-blocking (existing) | `EAGAIN`/`EPIPE`: state goes back | never waits |

## When it goes wrong

| Fault | What happens | Seen as |
| --- | --- | --- |
| Disk full or under 500 MB | helper exits (`space` or `write`) | `CallRecordingChanged false`, imsd log with the reason |
| Directory not writable | helper exits at once (`open`) | the same |
| Helper stopped (SIGSTOP) or disk stuck | writes refused for 2 s: the writer kills it and reports `stalled` at the kill, so a helper the kernel never lets die (D state) is reported too | the same |
| Helper killed | `EPIPE` or the reap (`exited`); the file keeps data up to the last size rewrite, at most 1 s stale | the same |
| No session user | nothing starts (`no-session`) | the same |
| imsd-media dies | the kernel closes the pipe; the helper finishes the file | the call ends (existing `OnMediaExit`) |
| imsd stops or dies | control EOF: imsd-media stops the recording at once. systemd then ends the unit (`KillMode=mixed`); a SIGKILL before the header rewrite loses at most 1 s of sizes | journal |
| pw-play dies mid-call | the play thread ends; channel 1 is silence from then on, as the user hears it | known upstream gap: the downlink stops for the rest of the call |
| Toggling fast | the latest wanted state wins; each `true` that reaches the writer makes a new file | file names count up |
| A late status from an earlier helper | ignored by generation | nothing |

No fault in recording reaches the audio threads: they only push to a
bounded queue.

## Upgrade and way back

imsd and imsd-media ship in one package, so both versions are never mixed.
The D-Bus additions only add members; a shell that does not know them
ignores them. Way back: the previous NixOS generation.

## Also in the patch

- The RTP socket gets `SOCK_CLOEXEC`: today pw-record and pw-play inherit
  root's bound RTP socket (F9). Upstream gap, reported to User.
- pw-play and pw-record get stdout on `/dev/null` and `close_range` too,
  through `SpawnAsSession`.

## Tests

- Engine (`tests/Engine`): `OnSetRecording` before the answer, on a change
  only, after the call; generation counts; `OnRecordingEnded` with the
  current generation turns it off, with an old one does nothing;
  `RecordingName` keeps `+` and digits, caps the length, gives `unknown`.
- Check phase (`checkPhase`, after `crafter-build test`; pytest,
  `hosts/fp4/imsd/test_record_helper.py`): `imsd-media --selftest` runs in
  the build. Selftest gains the recorder queue: the wait for its target,
  zero-fill, the cut of a burst past its maximum. Helper runs with `HOME`
  in the build directory:
  - a WAV with the right header, sizes and rate; file 0600, directories 0700;
  - an existing file at the name gives `-2`; all nine taken gives the
    `open` exit code;
  - a read-only `HOME` gives the `open` exit code;
  - a free-space floor above the disk's free space gives the `space`
    code (the floor is a test-only environment variable);
  - a name imsd never makes (`../escape`, a space, a slash) is refused.
- fp4, during the call: the helper's `/proc/<pid>/fd` holds only 0, 1
  and 2, and it runs as `lillecarl`. The check phase cannot show this:
  there imsd-media is not root and starts no helper through
  `SpawnAsSession`'s session path.
- fp4, call-test with recording: `SetRecording true` before the answer
  tap; mute in the middle; `SetRecording false` before the hang-up. Fetch
  the file and check: owner `lillecarl`, 0600, directory 0700; two
  channels at the negotiated rate; length within 1 s of the recorded
  span; channel 0 holds the phrase and is exactly zero while muted;
  channel 1 holds the four DTMF tones Twilio sends.
- fp4, failures: `chmod 500 ~/Recordings/Calls`, then `SetRecording true`:
  `CallRecordingChanged false`. `kill -STOP` the helper mid-call:
  `false` with `stalled` within 5 s, and `tx_mic` and `rx_played` still
  rise.

## Findings

Reviews: the advisor; two fresh subagents, one for faults and one for a
simpler design (2026-12-31); locktrust.

| # | Finding | Source | Decision |
| --- | --- | --- | --- |
| F1 | Interleaving from the mic or play thread drifts | advisor | accepted: one writer clock |
| F2 | `O_EXCL` collides on a second recording in the same second | advisor | accepted: `-2` to `-9` |
| F3 | Report `true` only once the file is open | advisor | refused: it needs an ack from the helper; a failure flips it within a tick |
| F4 | `PLAY=0` gives no decode, so no channel 1 | advisor | accepted: channel 1 is silence then; imsd sets `PLAY=1` |
| F5 | An unanswered call must leave no empty file | locktrust | accepted: no leg, no helper |
| F6 | Stop at a free-space floor | locktrust | accepted: 500 MB, `statvfs` in the helper |
| F7 | A late status from an earlier helper turns a newer recording off in the UI | fault review | accepted: generations both ways |
| F8 | With no session, `SpawnPw` runs the child as root | both reviews | accepted: no session, no recording; the helper refuses uid 0 |
| F9 | Descriptors leak into session-user children: status fd, imsd's stdout (the journal), the RTP socket | fault review | accepted: `close_range`, stdout `/dev/null`, `SOCK_CLOEXEC`, close-on-exec on `STATUS_FD`; helper reasons by exit code only |
| F10 | A stop wait on the control thread delays mute; a burst of toggles delays it without limit | both reviews | accepted: the control thread only stores the latest state |
| F11 | Zero-fill plus the play thread's catch-up bursts push channel 1 ever later | both reviews | accepted: a 40 ms jitter buffer cut back from 120 ms; a debt of dropped samples was planned first and refused, since a tick that meets the producer's mid-frame would book debt every frame and drop real audio |
| F12 | A stopped helper keeps `recording` true for ever | fault review | accepted: 2 s of drops kill it, `stalled` |
| F13 | `SIGKILL` after a reap can hit a reused pid; a blocking `waitpid` hangs on D state | fault review | accepted: `WNOHANG` only, no signal after the reap |
| F14 | The control thread ends at EOF while the audio threads still push | fault review | accepted: the Recorder lives in `main()`; EOF means off |
| F15 | `SpawnPw` drops stderr, has a fixed argv and searches `PATH` (the installed imsd-media is a wrapper) | both reviews | accepted: `SpawnAsSession` with an absolute path |
| F16 | Probing fd 3 is unreliable | both reviews | accepted: `STATUS_FD` |
| F17 | A pw-play that dies leaves channel 1 silent while `recording` stays true | fault review | refused: the file then matches what the user heard; the pw-play death is an existing upstream gap, reported |
| F18 | The planted-symlink test proves only `O_EXCL` for a user-run helper | simplicity review | accepted: the test uses an existing file |
| F19 | The RIFF size overflows at 18.6 h; a leg may run 24 h | fault review | accepted: 12 h limit |
| F20 | Two pipes into the helper, with the clock in the helper | simplicity review | refused for now: Ways, 5 |
| F21 | The engine's command queue is unbounded | fault review | refused here: it holds every D-Bus command already; the gate is polkit's Voice action |
| F22 | Channel 0 holds microphone audio, not our tone, during our DTMF | both reviews | accepted: documented under The file |
| F23 | The 1 MiB pipe hides a stopped helper for 16-33 s | diff review | accepted: the default 64 KiB; the leg test saw the 1 MiB pipe fail it |
| F24 | `stalled` is sent only at the reap, never for a helper in D state; the stall counts ticks | diff review | accepted: status at the kill; the stall timed by the clock |
| F25 | An unsent stop leaves the leg recording while the UI says off | diff review | accepted: `OnRecordingStopUnsent` turns it back on at the leg's generation |
| F26 | A leg with no control pipe takes `RECORD` and can never be told to stop | diff review | accepted: no `RECORD` then, and the recording ends (`control`) |
| F27 | The helper keeps imsd's journal stream if `/dev/null` cannot be opened; `close_range` unchecked | diff review | accepted: the child exits instead |
| F28 | Nothing runs the Recorder itself | diff review | accepted: leg tests in the check phase (both channels, a stop line, an unwritable home told back, a stopped helper told back) |
