# imsd: a second call over VoLTE (call waiting, hold, swap)

Status: stages 0-2 built and measured on fp4.
Refs domicile-svelte#167.

## The problem

On fp4 every call runs over imsd (measured 2026-12-31: with imsd stopped and
its registration lapsed, Tre sends calls to voicemail, never to the modem).
When a call is in progress, imsd answers a second INVITE with `486 Busy Here`
(`OnIncomingInvite`, implementations/main.cpp ~3866) and tells nobody. The
caller goes to voicemail, and the shell never sees the call.

The shell and Phone already handle a second modem call (domicile-svelte
bde2c0c9, VM phase `second_call`): a `Waiting` call shows over the first, with
Answer and Decline, and a held call gets Resume. imsd must give the shell a
waiting call, and hold.

## What imsd has today (c3b7d01, 1.2.7, plus croshome's patches)

References: E = interfaces/Imsd-Engine.cppm, M = implementations/main.cpp,
Msg = interfaces/Imsd-Messages.cppm, S = interfaces/Imsd-Sdp.cppm,
media = implementations/media.cpp.

- One call. The shell keeps `call_`, `callReply_`, `deadline_`, `dropCall_`,
  `mediaPid_`, `mediaCtl_`, and (recording patch) `mediaStatus_`/`statusBuf_`.
  `Execute` posts State and Deleted under `call_->Uni()` (M 3914-3936).
- `CallMachine` (E ~434) is one dialog as a pure reducer. Its `Dialog` keeps
  the route set, remote target, both tags and a rising CSeq in both directions
  (E 456-469). It never sends a request inside a dialog except BYE and CANCEL.
- `OnInviteResponse` returns at once for an incoming machine (E 610) and only
  takes `d_.invCseq` (E 616). The ACK builders take CSeq and branch from the
  first INVITE (Msg 488, 505). `AbsorbDialog` takes a route set from any
  response (E 1023).
- SDP: `o=` uses one random number as session id and version, drawn at each
  build (S 110, 338). `a=sendrecv` is fixed (S 149, 356); `ParseAnswer` reads
  no direction. An incoming call keeps `localSdp_` (E 889) and answers a
  network re-INVITE with it. An outgoing call answers one with a new offer and
  a new session id (E 726-733): an RFC 3264 §8 fault today.
- No timer runs for an Active call (M 1883, E 846).
- One RTP port (`RTP_PORT`, 50004), also passed to `imsd-media` as the
  daemon's port, not the machine's (M 3954). `imsd-media` binds with
  `SO_REUSEADDR` (media 863), filters no source, and latches onto the first
  sender (media 1203-1218). It exits with code 3 after `MEDIA_TIMEOUT` (6 s)
  without RTP (media 846, 1187), and imsd then sends BYE (E 834-840).
- imsd never sends a session refresh (RFC 4028), although its own INVITE
  offers `refresher=uac` (Msg 436). So far the network has always refreshed.
- D-Bus methods reply before the engine runs the command (M 4125-4138).
- Polkit: every gated call method uses `net.catcrafts.IMS1.Voice`.

Faults found on the way, outside this feature (reported to User, as imsd is
not our project):

- A hold from the far end ends the call: the peer stops RTP, the leg times
  out after 6 s, and imsd sends BYE. imsd also answers its sendonly with
  sendrecv.
- An outgoing call answers a network re-INVITE with a new session id.
- A CANCEL that crosses our 200 ends an Active incoming call without a BYE
  (E 750-752).

## Stage 0: look at what the network sends (done)

`imsd-dump-waiting-invite.patch` writes a second INVITE to
`imsd-invite-waiting.raw` (when `DUMP_SIP=1`) before the 486. One test call
answers these open questions:

- Does the INVITE carry `Alert-Info: <urn:alert:service:call-waiting>`, or an
  `application/vnd.3gpp.cw+xml` part (a multipart body), or `Expires`?
- Preconditions (`a=des`/`a=curr`), `Require`/`Supported`, `Session-Expires`?

Measured on fp4 build 169, 2027-01-01 23:31, Tre: call A from Twilio
answered, then call B from 46elks. imsd answered B with 486. B's INVITE:

- No `Alert-Info`, no cw+xml part (a single `application/sdp` body), no
  `Expires`. So this is terminal-based call waiting: the phone adds the CW
  `Alert-Info` to its own 180, and imsd needs neither a multipart parser nor
  an Expires deadline on this network.
- No preconditions: no `a=curr`/`a=des`, no `Require`. `Supported: timer,
  100rel, replaces, tdialog`.
- `Session-Expires: 1800` with no refresher, `Min-SE: 600`.
- The offer: `a=sendrecv`, PCMA, G729, AMR (both alignments),
  telephone-event (46elks is narrowband).
- `Accept-Contact` carries the mmtel ICSI and our instance id with
  `require;explicit`: the network sends it only to our registered contact.
- 46elks logged B as answered for 1 s with its beep played: the 486 went to
  forward-on-busy (voicemail), which took B. So a declined waiting call also
  reaches voicemail, not a busy tone.

The raw dump holds identity headers. It was read on the phone and deleted.

## Design

### Slots

A `Slot` struct holds everything one call needs: the `CallMachine`, the
`reply` channel (a request that came in on a server port has its own,
M 1853), the media pid, control pipe and status pipe with its buffer, the
deadline, the drop flag and the RTP port. The shell keeps `Slot front_`
(what the user hears) and `std::optional<Slot> other_` (waiting or held).
Never more than two calls.

- `Execute(Slot&, actions)`, `MaybeDrop(Slot&)`, `StartMedia(Slot&)`,
  `StopMedia(Slot&)`, reaping, status reading, DTMF, mute and record all take
  the slot. No action touches the other slot.
- Routing by Call-ID (responses ~1918, requests ~3828) looks in both slots.
- HangUp, Accept, SendDtmf, SetMuted and SetRecording find their call by uni
  in either slot.
- Both slots end on: shutdown (M 1891), a failed registration (M 2789), and
  an emergency dial (M 3522-3534).
- `closeFlowWhenIdle_` closes the flow only when both slots are empty.
- Refresh, reconnect, resubscribe, keepalive and `WakeAt` test "any call".
  Because `other_` exists only beside a front call, the existing `call_`
  tests stay right; they are renamed to say so.
- When the front call ends by any path while `other_` exists, `other_` moves
  to the front. A waiting call then becomes a plain incoming call, with a
  `CallStateChanged(incoming)` signal, and Accept works on it. A held call
  stays held.

### Ports

A new call takes the port of the pair {`RTP_PORT`, `RTP_PORT + 2`} that the
other live call does not use, and keeps it for life. `StartMedia` passes the
slot's port. croshome opens 50006 beside 50004 on the ims interface. Reason:
`imsd-media` latches onto the first sender and plays any packet with the
right payload type, so a held peer's RTP on a shared port would take over the
foreground call (and refresh its liveness).

### A second INVITE

- The front call is Active (or held, see below) and `other_` is empty: make
  `other_` from the INVITE and run `OnInvite` (488 path, preconditions,
  100/180). The 180 carries `Alert-Info: <urn:alert:service:call-waiting>`
  (TS 24.615 §4.5.5.3.2: required when the INVITE has no cw+xml part). Then
  CallAdded with state `"waiting"`. The front call's media stays.
- A multipart/mixed body (TS 24.615 §4.4.1, network-based CW): Tre sends
  none (stage 0), so no parser now. Such an INVITE gets the 488 it gets today.
- The front call is not Active, or `other_` is in use: 486 as today.
- The caller gives up (CANCEL, with `Reason: SIP;cause=408` when the network's
  CW timer runs out): `other_` ends as a first call does.
- Tre sends no `Expires` (stage 0). The 120 s ring budget ends with 480
  (correct for CW); the network's own CW timer usually CANCELs first.
- Decline: 486 (UDUB, starts forward-on-busy, TS 24.615 §4.5.5). On Tre the
  caller then reaches voicemail (stage 0).

"waiting" is the name the shell layer gives an incoming machine in
`other_`. No new engine state.

### SDP state in CallMachine

The machine keeps, for both directions: the session id (fixed for the call),
the version, the local direction, the remote direction, and the last SDP it
sent. Every offer and answer is built from these. The version rises by one
when the SDP changes. `Offer`/`AnswerSpec` gain a direction. `ParseAnswer`
and the offer parser read the direction. When preconditions were used, the
re-INVITE keeps the met `a=curr`/`a=des` lines (both sides sendrecv, TS 24.610
Annex A), and sends no `Require: precondition`.

Direction rules (RFC 3264 §6.1, §8.4; TS 24.610):

| we want | remote sends now | our offer |
|---|---|---|
| hold | sendrecv | sendonly |
| hold | sendonly (it holds us) | inactive |
| resume | sendrecv | sendrecv |
| resume | sendonly | recvonly |

Our answer to a network offer: its sendonly gets recvonly (or inactive while
we hold), its inactive gets inactive, its sendrecv gets sendrecv (or sendonly
while we hold).

### Hold and resume in CallMachine

- A separate client transaction for a re-INVITE: its CSeq, branch, kind
  (hold or resume), and start time. Its own response handler, for both
  directions. The ACK builders take a CSeq and branch. `d_.invCseq` stays the
  first INVITE's (CANCEL uses it). The route set does not change from a
  re-INVITE's response.
- The re-INVITE carries Contact (with the mmtel ICSI tag), Supported
  (`100rel, timer`), Allow, and `Session-Expires` with the current interval
  and the current refresher, so the far end keeps its timer.
- `Hold()`: only in Active, with no re-INVITE open and no network INVITE or
  UPDATE transaction open (an incoming call whose 200 has had no ACK counts as
  open).
- On the 200: ACK. For a hold, stop the media then. For a resume, start it
  with the remote address from the 200's SDP. Media never stops before the
  hold is agreed, so a failed hold leaves a working call.
- 491: retry once, after 2.1-4 s when we own the Call-ID (our outgoing call),
  after 0-2 s otherwise (RFC 3261 §14.1). Another failure: keep the state,
  log, and signal it.
- 408, 481, or no final within 32 s (Timer B): the dialog is gone. Send BYE
  and end the call (RFC 3261 §12.2.1.2).
- A network INVITE or UPDATE with SDP while our re-INVITE is open: 491
  (RFC 3261 §14.2, RFC 3311 §5.2). A bodyless refresh still gets 200.
- A timer for an Active call: the open re-INVITE's Timer B and the 491 retry.
  `WakeAt` knows both.

### Hold from the far end

A network offer of sendonly or inactive is answered per the table, and the
media leg's RTP timeout is suspended until a sendrecv offer returns. This
also fixes the first fault above. It ships in stage 2, with our own hold.

### Liveness of a held call

imsd sends no RTCP, and a held leg has no media process. The only end signal
is the far end's BYE or the session timer. Stage 2's fp4 test holds a call
for 5 minutes on Tre. If Tre drops it, a held leg needs an RTCP sender, which
is its own change.

### Recording, mute and DTMF on hold

- `Hold()` ends a recording: it clears the recording flag and emits
  Recording "0" before the media stops. SetRecording on a held call is
  refused. Resume does not restart it.
- Mute stays on the machine and carries over the hold.
- SendDtmf on a held call is refused.

### D-Bus

Methods named as ModemManager's Voice interface names them, as the shell
already uses those names for the modem:

- `HoldAndAccept()`: (a) a waiting call: hold the front call (skip if it is
  already held), accept `other_` when the hold has its 200, then swap. (b) A
  held call and no waiting call: hold the front call if there is one, resume
  the held call, swap.
- `HangupAndAccept()`: BYE the front call, accept `other_`, move it to the
  front.
- `Accept(uni)` on a waiting call is refused, as ModemManager refuses it.
- `HangUp(uni)` works on either slot.

The methods reply once the command is taken, not when the re-INVITE ends,
as every imsd method does (M 4125-4138). A failed hold or resume is a signal:
`CallStateChanged` keeps the old state, with reason `"hold-failed"` or
`"resume-failed"`.

HoldAndAccept in flight, the other events:

- The waiting call is CANCELled before the hold has its 200: when the 200
  comes, resume the front call at once.
- The waiting call is CANCELled after the hold: the front call stays held,
  and the shell shows Resume.
- The front call ends (BYE, media exit, Timer B) while the hold waits: accept
  the waiting call.
- A CANCEL that crosses the waiting call's 200: no ACK comes, and the call
  ends after Timer H (32 s). This is the fault above, also fixed here: a
  CANCEL after our 200 changes nothing.

Polkit: all behind `net.catcrafts.IMS1.Voice`, so the lock rules need no new
action. The locktrust session checks that the polkit variant allows the two
new methods on a locked desk.

### The shell (domicile-svelte shared/modem)

- ims.ts: `waiting` maps to `CallState.Waiting`.
- client.ts: for an IMS call, a Waiting answer and Resume call imsd
  `HoldAndAccept`, and "end and answer" calls `HangupAndAccept`. Today
  `accept()` always calls imsd `Accept` for an IMS call, and `holdAndAccept`
  goes to ModemManager only.
- The reasons `hold-failed`/`resume-failed` show as a short note in Phone.
- The VM fake of imsd gains both methods, so `second_call` covers the IMS
  line.

## Stages

0. Dump the second INVITE (built). Fill in its section.
1. Slots, ports, the waiting call: ring with the CW Alert-Info, show,
   decline, `HangupAndAccept`, caller gives up, promotion when the front call
   ends. No re-INVITE. This alone ends the silent voicemail.
   Built as `imsd-call-waiting.patch`. The fresh review found one fault,
   fixed before landing: a call that the media reap had ended still saw its
   stale setup deadline in the same tick. The review also added two 486
   cases that keep the old behaviour: a call waiting behind an emergency
   call, and one under a binding the network has ended. Measured on fp4
   builds 171 and 172 (2027-01-02), Twilio as A and 46elks as B: decline,
   the caller giving up, A ending first (B rings as incoming), and
   `HangupAndAccept` all pass. B's media runs on port 50006. Answer by touch
   in Phone works, and so does the lock screen's Answer on a locked phone.
   Open: imsd's shell (main.cpp) has no tests of its own, so promotion and
   the slot loop are proven on fp4 only.
2. SDP state, the re-INVITE transaction, hold and resume, far-end hold,
   `HoldAndAccept`, swap, the races above.
   Built as `imsd-call-waiting-hold.patch`. A fresh review of the diff
   found six faults, each fixed with an engine test that fails without
   the fix:
   - an early UPDATE that started a second media leg;
   - an inactive answer to our hold, read as a far-end hold;
   - a bodyless re-INVITE answered with no offer;
   - a retransmitted 491 that cancelled the retry;
   - a swap during an open resume;
   - a recording that started while a hold was open.
   The same pass made these changes: the 200 to an in-dialog request
   echoes every Via, Direction() reads the audio section only, an ACK
   ends the wait only for its own INVITE, and a reliable 18x to a
   re-INVITE gets a PRACK. HangupAndAccept also resumes a held call.
   Measured on fp4 build 173 (2027-01-02), Twilio as A and 46elks as B:
   - HoldAndAccept holds A (sendonly re-INVITE, 200 from Tre) and
     answers B. Swap twice, end B, and A stays held; HoldAndAccept
     resumes A. A held leg sends 0 RTP packets in 3 s, the front leg
     about 150.
   - On a locked phone, the lock screen's Answer on B holds A, Hang up
     ends B, and Resume takes A back. The lock screen offers no swap
     while one call is up.
   - A call held alone for 5 minutes survives on Tre and resumes with
     RTP, with no RTCP from imsd.
   Open: the shell's slot and swap code (main.cpp) has no tests of its
   own. It is proven on fp4 and in the VM fake only.

Each stage lands as its own croshome patch on imsd, with imsd's own tests,
and a fresh review of the diff.

## Tests

- imsd unit tests (tests/):
  - stage 1: a second INVITE in each state of the front call; CANCEL of the
    waiting call; the front call ending while the other waits; port choice
    after a swap and after HangupAndAccept.
  - stage 2: the hold and resume re-INVITE (CSeq, branch, route set in
    Record-Route order and From/To reversed for an incoming dialog, Contact,
    Session-Expires, SDP session id, version and direction); its ACK; 491
    both ways; 408/481/Timer B; a network refresh while held (outgoing and
    incoming dialog); a far-end hold and resume.
- fp4, with two outside callers: Twilio (A) and 46elks (B):
  1. A calls, answer. B calls: waiting shows, with a tone; A still hears us.
     Decline B: B gets busy or voicemail (check which), A unchanged.
  2. B calls, B hangs up before an answer: the card goes.
  3. B calls, A hangs up: B becomes a normal incoming call; answer it.
  4. B calls, HangupAndAccept: A ends, B talks.
  5. (stage 2) B calls, HoldAndAccept: the pcap shows the re-INVITE with
     sendonly and its 200, no RTP from us to A, B talks. Swap twice. End B:
     A stays held; Resume: A talks again.
  6. (stage 2) Hold A for 5 minutes: it survives, then resumes.
  Each step is checked by the journal, D-Bus signals, a pcap on the ims
  interface and a screenshot of Phone.

## Not covered

- Conference (three parties): TS 24.605, the network's conference factory
  URI and REFER. Its own design.
- A second outgoing call while one is on.
- RTCP.
- Calls on the modem (CS): this network gives fp4 none.

## Upstream

imsd is Catcrafts' project. These patches live in croshome. Sending them
upstream, and reporting the faults above, needs User's approval.
