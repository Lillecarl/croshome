# imsd: a second call over VoLTE (call waiting, hold, swap)

Status: design, not built. Refs domicile-svelte#167.

## The problem

On fp4 every call runs over imsd (measured 2026-12-31: with imsd stopped and
its registration lapsed, Tre sends calls to voicemail, never to the modem).
When a call is in progress, imsd answers a second INVITE with `486 Busy Here`
(`OnIncomingInvite`, implementations/main.cpp ~3866) and tells nobody. The
caller goes to voicemail, and the shell never sees the call.

The shell and Phone already handle a second modem call (domicile-svelte
bde2c0c9, VM phase `second_call`): a `Waiting` call shows over the first, with
Answer (ModemManager `HoldAndAccept`) and Decline. A held call gets Resume.
imsd must give the shell the same two things: a waiting call, and hold.

## What imsd has today (c3b7d01, 1.2.7)

- One call: `std::optional<CallMachine> call_` (47 uses in main.cpp), one
  `deadline_`, one `mediaPid_`, one `callReply_`.
- `CallMachine` (interfaces/Imsd-Engine.cppm ~434) is one dialog as a pure
  reducer. States: Dialing, Ringing, Incoming, Active, Terminated. The
  terminating side sends 100 and 180 itself, and handles CANCEL (200 + 487).
- No hold. A re-INVITE or UPDATE from the network gets a 200 with the same
  SDP (~591). imsd never sends a re-INVITE.
- One RTP port, `RTP_PORT` (50004). It goes into each CallMachine's SDP and
  into the `imsd-media` argv. One `imsd-media` process for each answered call.
- D-Bus `net.catcrafts.IMS1`: Dial, HangUp(uni), Accept(uni), SendDtmf,
  GetCalls, CallAdded/CallStateChanged/CallDeleted. croshome patches add
  SetMuted(uni,b) and SetRecording(uni,b).

## Design

### Two call slots

`call_` stays the call the user hears: the foreground slot. A new
`std::optional<CallMachine> other_` holds the second call, which is waiting
(incoming, not answered) or held. There are never more than two calls. Each
slot has its own deadline, media pid and record/mute state. These move into a
small `Slot` struct, so a swap moves a whole slot.

Every place that routes by Call-ID (`OnResponse` ~1918, `OnRequest` ~3828)
looks in both slots. A message for neither slot is handled as today.

`WakeAt`, the keepalive check (~1881), the registration-failure path (~2789)
and the flow-reopen paths look at both slots. A failed registration ends both.

### Ports

Slot A uses `RTP_PORT`, slot B uses `RTP_PORT + 2`. A CallMachine keeps the
port it was made with for its whole life: a swap does not change ports.
Reason: a held peer can still send RTP (hold music, or a peer that ignores the
direction). With one shared port, those packets would reach the other call's
`imsd-media`. croshome opens 50006 as well as 50004 on the ims interface.

### A second INVITE

- `call_` is Active and `other_` is empty: make `other_` from the INVITE and
  run `OnInvite` as for a first call (488 path, preconditions, 100/180). Then
  announce it with CallAdded, state `"waiting"`. The first call's media stays
  as it is. The shell plays a short tone (it does so for a modem `Waiting`).
- `call_` is not Active (dialing, ringing, incoming), or `other_` is in use:
  486 as today.
- The caller gives up (CANCEL): `other_` ends, CallDeleted, as a first call.
- The waiting call's ring budget runs out: the machine's own deadline ends it.

`StateStr` gains `"waiting"` for an Incoming machine in slot B. This is a
name in the shell layer, not a new engine state.

### Hold and resume in CallMachine

New engine inputs, pure like the rest:

- `Hold()`: only in Active, not while an offer of ours is open. It builds a
  re-INVITE in the dialog: the next CSeq, the current route set and target,
  and the last SDP we sent with the origin version + 1 and `a=sendonly`
  (TS 24.610, the holding UE's SDP from sendrecv; section number not
  checked). Actions: StopMedia, then send.
- `Resume()`: the same, with `a=sendrecv`. On the 200: ACK, then StartMedia
  with the remote address from the 200's SDP (it may change).
- The 200 to our re-INVITE: ACK it. A 491: retry once after 2.1-4 s (RFC 3261
  14.1). Any other final: the call keeps its state, and imsd logs it. A held
  call that fails to resume stays held, and the shell can try again.
- A re-INVITE from the network while we hold: 200 with our sendonly SDP, not
  sendrecv.
- `Held()` is a flag beside the state, not a new state. D-Bus shows `"held"`.

Session timers (RFC 4028) keep refreshing a held dialog as today.

### D-Bus

Methods, named as ModemManager's Voice interface names them, as the shell
already calls those:

- `HoldAndAccept()`: with a waiting call, hold `call_`, then accept `other_`
  when the hold re-INVITE has its 200, then swap the slots. With a held call
  and no waiting call, hold `call_` (if any), resume `other_`, and swap.
- `HangupAndAccept()`: BYE `call_`, accept `other_`, then move it to slot A.
- `Accept(uni)` on a waiting call is refused, as ModemManager refuses it. The
  shell already routes a Waiting answer to HoldAndAccept.
- `HangUp(uni)` works on either slot. When the foreground call ends and the
  other is held, the held call stays held (the user resumes it), and it moves
  to slot A.

All of them sit behind the same polkit action as Accept
(`net.catcrafts.IMS1.Voice`), so the lock rules need no new action. The
locktrust session checks that the polkit variant allows the new methods on a
locked desk.

Order of work in HoldAndAccept: the hold first, then the answer. If the hold
fails, do not answer: the caller keeps ringing, and the error goes back to
the D-Bus caller. Two live media legs at once are never allowed.

### Mute and recording

Both are per call and live in the slot. A held call's media is stopped, so
its recording ends at hold. Resume does not restart a recording. Mute stays
set across a hold.

### The shell (domicile-svelte shared/modem)

- ims.ts: `waiting` maps to `CallState.Waiting`.
- client.ts: on an IMS call, a Waiting answer and Resume call imsd
  `HoldAndAccept`, and "end and answer" calls `HangupAndAccept`.
- The VM fake of imsd gains both, so `second_call` covers the IMS line.

## Stages

1. Waiting call: ring, show, decline, `HangupAndAccept`, caller gives up. No
   re-INVITE yet. This alone ends the silent voicemail.
2. Hold: `Hold`/`Resume` in CallMachine, `HoldAndAccept`, swap, resume after
   the foreground call ends.

Each stage lands as its own croshome patch on imsd, with imsd's own tests.

## Tests

- imsd unit tests (tests/): the hold and resume re-INVITE (CSeq, route set,
  SDP version and direction), 491 retry, a network re-INVITE while held, a
  second INVITE in each state of the first call.
- fp4, with two outside callers: the Twilio number (A) and the 46elks number
  (B), both national:
  1. A calls, answer. B calls: waiting shows, A still hears us. Decline B:
     B gets busy, A is unchanged.
  2. B calls again, B hangs up before an answer: the card goes.
  3. B calls, HangupAndAccept: A ends, B talks.
  4. (stage 2) B calls, HoldAndAccept: the pcap shows the re-INVITE with
     sendonly and its 200, no RTP from us to A, B talks. Swap twice. End B:
     A stays held, Resume: A talks again.
  Each step is checked by the journal, D-Bus signals, a pcap on the ims
  interface and a screenshot of Phone.

## Not covered

- Conference (three parties): TS 24.605, the network's conference factory
  URI and REFER. Its own design.
- A second outgoing call while one is on (dial while active).
- Calls on the modem (CS): this network gives fp4 none.

## Upstream

imsd is Catcrafts' project. These patches live in croshome. Sending them
upstream needs User's approval.
