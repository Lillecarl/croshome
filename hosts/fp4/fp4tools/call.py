"""An automated VoLTE call test: Twilio calls the FP4, the tool answers it on the lock screen.

Twilio places the call and records both directions, one channel each. On the
FP4 the tool answers by touch, turns Speaker on and off, speaks a phrase into
the microphone through the loudspeaker, mutes the call through imsd and speaks
it again, and hangs up by touch. It reads the sound route after each step.
After the call it reads imsd's media counters and the loudness of the FP4's
channel: the phrase must be loud there unmuted and absent muted.

The phrase comes from espeak-ng and the transcript from whisper.cpp with its
English model, all from ``tools.nix`` beside this file, built on this host.

The Twilio API key is read from ``/run/secrets/lillecarl/TWILIO_*`` (croshome
``home/twilio.nix``). The caller ID must be verified on the Twilio account.
"""

from __future__ import annotations

import io
import json
import pathlib
import re
import shlex
import sys
import tempfile
import time
import wave
from dataclasses import asdict, dataclass
from typing import TYPE_CHECKING, Final

import anyio
import httpx
import numpy as np

from .desk import Desk, as_desk, domicile, status, wake
from .touch import press

if TYPE_CHECKING:
    from .link import Phone

FP4_NUMBER: Final = "+46761954367"
CALLER_ID: Final = "+46736330876"
API: Final = "https://api.twilio.com/2010-04-01"
SECRETS: Final = "/run/secrets/lillecarl"
#: busctl's service, object and interface for imsd's call methods.
IMSD: Final = "net.catcrafts.IMS1 /net/catcrafts/IMS1 net.catcrafts.IMS1"

#: Lock screen buttons, CSS px. While it rings the right button answers; during
#: the call it is Speaker, and the left one hangs up.
ANSWER: Final = (280.0, 856.0)
SPEAKER: Final = ANSWER
HANG_UP: Final = (152.0, 856.0)

#: Speech, not a tone: a steady sine faded to nothing after about 1 s on the
#: way to Twilio (measured 2026-12-31, call CA18cea811), as noise suppression does.
PHRASE_DIGITS: Final = "7492"
PHRASE: Final = "Fairphone microphone test. " + ", ".join(PHRASE_DIGITS) + "."
PHRASE_PATH: Final = "/tmp/fp4-call-phrase.wav"
WHISPER_RATE: Final = 16000
#: Seconds kept before and after the phrase: the clock is the answer tap, and
#: Twilio's recording starts a little after it.
PHRASE_MARGIN: Final = 1.5
SPEECH_OVER_FLOOR: Final = 4.0
#: A muted uplink carries encoded zeros: under its call's floor, never the
#: phrase's 15 (the floor includes Twilio's own silence and the room).
MUTED_UNDER_FLOOR: Final = 2.0
#: Where imsd's recording helper writes, in the session user's home.
RECORDINGS: Final = "/home/lillecarl/Recordings/Calls"
#: RMS a recorded channel reaches with the phrase (2000-7000 on the uplink,
#: measured 2026-12-31) or a rendered DTMF tone, and room noise (about 100)
#: does not.
RECORDED_SOUND: Final = 500.0
#: The loudspeaker's volume while the phrase plays. At the desk's 0.10 the
#: microphone heard it barely over the room.
PHRASE_VOLUME: Final = "0.6"
DIGITS: Final = "1234"
#: Twilio stays silent this long after the digits, so the phrase is alone on
#: the FP4's channel. The network ends an unanswered call after about 25 s.
SILENCE_SECONDS: Final = 45
RING_TIMEOUT: Final = 30
#: The shell switches the card profile after a tap; measured about 1 s on fp4.
ROUTE_SETTLE_SECONDS: Final = 8.0
AMP: Final = "aw882xx_pa_switch_r"

INCOMING: Final = re.compile(r"imsd: incoming call (?P<call>ims-call-\d+)")
#: imsd-media's summary at the end of a call: ``key=value`` pairs after the
#: prefix, as ``imsd-media: codec=AMR tx=719 rx_dtmf=40 tones=4``. A line
#: without the prefix (``imsd: call ims-call-3 ended``) does not match.
MEDIA: Final = re.compile(r"imsd-media: (?P<pairs>codec=.*)")


@dataclass(frozen=True, slots=True)
class Route:
    """Where call sound goes: the card profile, the loudspeaker amplifier and the microphone's mute."""

    profile: str
    amp_on: bool
    mic_muted: bool

    @property
    def earpiece(self) -> bool:
        return "Earpiece" in self.profile and not self.amp_on

    @property
    def speaker(self) -> bool:
        return "Speaker" in self.profile and self.amp_on


@dataclass(frozen=True, slots=True)
class Step:
    name: str
    route: Route
    ok: bool


def route_of(dump: str, amp: str) -> Route:
    """The route from ``pw-dump`` output and ``amixer cget`` of the amplifier switch.

    The amplifier's value 0 is On: the driver names its enum items that way round.
    """
    profile, muted = "", False
    # pw-dump is an array of objects of many shapes; only two fields are read.
    for obj in json.loads(dump):
        info = obj.get("info") or {}
        name = info.get("props", {}).get("device.name") or info.get("props", {}).get(
            "node.name", ""
        )
        params = info.get("params", {})
        if name == "alsa_card.platform-sound" and params.get("Profile"):
            profile = params["Profile"][0].get("name", "")
        if name.startswith("alsa_input.platform-sound.") and params.get("Props"):
            muted = bool(params["Props"][0].get("mute"))
    values = re.search(r": values=(\d)", amp)
    return Route(profile, values is not None and values[1] == "0", muted)


def media_of(log: str) -> dict[str, str]:
    """imsd-media's last summary in ``log``, as its ``key=value`` pairs."""
    found = MEDIA.findall(log)
    if not found:
        return {}
    return dict(pair.split("=", 1) for pair in found[-1].split() if "=" in pair)


def twiml(digits: str = DIGITS, silence: int = SILENCE_SECONDS) -> str:
    return (
        "<Response>"
        '<Say language="sv-SE">Testsamtal.</Say>'
        f'<Play digits="{digits}"/>'
        f'<Pause length="{silence}"/>'
        "</Response>"
    )


def channels(
    wav: bytes, start: float = 0.0, end: float | None = None, rate: int = WHISPER_RATE
) -> list[bytes]:
    """Each channel of a 16-bit WAV from ``start`` to ``end`` seconds, as a mono WAV at ``rate``.

    whisper.cpp heard nothing in 25 s of an 8 kHz call channel, and only a few
    words in the phrase's own 6 s at 8 kHz; the same 6 s at 16 kHz gave three of
    the four digits (measured 2026-12-31, call 8, model small.en).
    """
    with wave.open(io.BytesIO(wav)) as file:
        have, count = file.getframerate(), file.getnchannels()
        if file.getsampwidth() != 2:
            raise ValueError(f"{file.getsampwidth() * 8}-bit audio, not 16")
        frames = np.frombuffer(file.readframes(file.getnframes()), "<i2")
    cut = slice(round(start * have), None if end is None else round(end * have))
    mono: list[bytes] = []
    for n in range(count):
        samples = frames[n::count][cut].astype(float)
        times = np.arange(round(len(samples) * rate / have)) * have / rate
        resampled = np.interp(times, np.arange(len(samples)), samples)
        out = io.BytesIO()
        with wave.open(out, "wb") as file:
            file.setnchannels(1)
            file.setsampwidth(2)
            file.setframerate(rate)
            file.writeframes(resampled.round().astype("<i2").tobytes())
        mono.append(out.getvalue())
    return mono


def digits_heard(transcript: str) -> str:
    """The digits in ``transcript``, in order: whisper writes "7, 4" or "seven four"."""
    words = {
        "zero": "0",
        "oh": "0",
        "one": "1",
        "two": "2",
        "three": "3",
        "four": "4",
        "five": "5",
        "six": "6",
        "seven": "7",
        "eight": "8",
        "nine": "9",
    }
    return "".join(
        words.get(token, token)
        for token in re.findall(r"[a-z]+|\d", transcript.lower())
        if token.isdigit() or token in words
    )


def loudness(wav: bytes, start: float, end: float) -> list[float]:
    """Each channel's RMS from ``start`` to ``end`` seconds over its quiet half-second RMS.

    A channel that carries the phrase reads far over 1 (measured 2026-12-31:
    15 on fp4's channel); a dead uplink reads about 1, its noise floor
    against itself. The quiet is the 20th percentile of the half seconds: in
    an 11 s call speech and DTMF echo filled half of them, so the median was
    no floor.
    """
    with wave.open(io.BytesIO(wav)) as file:
        rate, count = file.getframerate(), file.getnchannels()
        frames = np.frombuffer(file.readframes(file.getnframes()), "<i2")
    ratios: list[float] = []
    for n in range(count):
        samples = frames[n::count].astype(float)
        half = rate // 2
        blocks = [
            samples[i : i + half] for i in range(0, len(samples) - half + 1, half)
        ]
        floor = (
            float(np.percentile([np.sqrt(np.mean(b**2)) for b in blocks], 20))
            if blocks
            else 0.0
        )
        part = samples[max(0, round(start * rate)) : round(end * rate)]
        level = float(np.sqrt(np.mean(part**2))) if len(part) else 0.0
        ratios.append(level / floor if floor else 0.0)
    return ratios


def digits_match(want: str, heard: str) -> bool:
    """Whether ``heard`` holds all of ``want`` in order but one digit: the loudspeaker to microphone path loses a word now and then."""
    # Longest common subsequence, by rows.
    row = [0] * (len(heard) + 1)
    for digit in want:
        diagonal = 0
        for j, other in enumerate(heard, 1):
            diagonal, row[j] = (
                row[j],
                diagonal + 1 if digit == other else max(row[j], row[j - 1]),
            )
    return row[-1] >= len(want) - 1


TOOLS_NIX: Final = pathlib.Path(__file__).with_name("tools.nix")


async def build_tools() -> pathlib.Path:
    """The store path of ``tools.nix``: ``bin/espeak-ng``, ``bin/whisper-cli`` and ``share/whisper``."""
    done = await anyio.run_process(
        ["pynix", "build", "--file", str(TOOLS_NIX), "--print-out-paths"]
    )
    return pathlib.Path(done.stdout.decode().split()[-1])


async def speech(tools: pathlib.Path, text: str) -> bytes:
    done = await anyio.run_process(
        [str(tools / "bin/espeak-ng"), "-s", "140", "--stdout", text]
    )
    return done.stdout


async def transcribe(tools: pathlib.Path, wav: bytes) -> str:
    with wave.open(io.BytesIO(wav)) as file:
        # whisper-cli 1.9.5 dies with SIGSEGV on a clip with next to no audio.
        if file.getnframes() < file.getframerate():
            return ""
    with tempfile.NamedTemporaryFile(suffix=".wav") as file:
        file.write(wav)
        file.flush()
        done = await anyio.run_process(
            [
                str(tools / "bin/whisper-cli"),
                "-m",
                str(tools / "share/whisper/ggml-small.en.bin"),
                "-f",
                file.name,
                "-nt",
                "-np",
                "-t",
                "4",
            ]
        )
    return done.stdout.decode().strip()


class Twilio:
    def __init__(self, http: httpx.AsyncClient, account: str) -> None:
        self._http = http
        self._base = f"{API}/Accounts/{account}"

    async def call(self, to: str, caller: str) -> str:
        made = await self._http.post(
            f"{self._base}/Calls.json",
            data={
                "To": to,
                "From": caller,
                "Twiml": twiml(),
                "Record": "true",
                "RecordingChannels": "dual",
                "Timeout": str(RING_TIMEOUT),
            },
        )
        body = made.json()
        if made.is_error:
            raise RuntimeError(
                f"Twilio refused the call: {made.status_code} {body.get('message')}"
            )
        return body["sid"]

    async def ended(self, sid: str) -> dict[str, str]:
        """The call once it has ended, with its status and duration."""
        # Twilio tells only a public StatusCallback URL when a call ends; this host has none.
        with anyio.fail_after(SILENCE_SECONDS + 60):
            while True:
                call = (await self._http.get(f"{self._base}/Calls/{sid}.json")).json()
                if call["status"] in {
                    "completed",
                    "busy",
                    "failed",
                    "no-answer",
                    "canceled",
                }:
                    return call
                await anyio.sleep(2)

    async def recording(self, sid: str) -> bytes:
        """The call's recording as a two-channel WAV, once Twilio has finished it."""
        with anyio.fail_after(120):
            while True:
                found = (
                    await self._http.get(f"{self._base}/Calls/{sid}/Recordings.json")
                ).json()["recordings"]
                if found and found[0]["status"] == "completed":
                    break
                await anyio.sleep(3)
        got = await self._http.get(
            f"{self._base}/Recordings/{found[0]['sid']}.wav",
            params={"RequestedChannels": "2"},
            follow_redirects=True,
        )
        got.raise_for_status()
        return got.content


async def secret(name: str) -> str:
    return (await anyio.Path(f"{SECRETS}/{name}").read_text()).strip()


async def read_route(phone: Phone) -> Route:
    dump = await phone.text(as_desk(Desk.USER, "pw-dump"))
    amp = await phone.text(f"amixer -c0 cget name={AMP}")
    return route_of(dump, amp)


async def settled(phone: Phone, want: str) -> Route:
    """The route once its ``want`` property holds, or as it is when the wait ends."""
    route = await read_route(phone)
    # PipeWire would tell through pw-dump --monitor, but a profile switch is
    # several objects changing; a few reads within a bound say it as well.
    with anyio.move_on_after(ROUTE_SETTLE_SECONDS):
        while not getattr(route, want):
            await anyio.sleep(0.5)
            route = await read_route(phone)
    return route


async def speak(phone: Phone) -> tuple[float, float]:
    """The phrase through the loudspeaker, louder than the desk's volume, which it then gets back.

    Returns when it started and ended, on :func:`time.monotonic`.
    """
    sink = "@DEFAULT_AUDIO_SINK@"
    was = (await phone.text(as_desk(Desk.USER, f"wpctl get-volume {sink}"))).split()[1]
    await phone.run(as_desk(Desk.USER, f"wpctl set-volume {sink} {PHRASE_VOLUME}"))
    try:
        start = time.monotonic()
        await phone.run(as_desk(Desk.USER, f"pw-play {shlex.quote(PHRASE_PATH)}"))
        return start, time.monotonic()
    finally:
        await phone.run(as_desk(Desk.USER, f"wpctl set-volume {sink} {was}"))


async def set_flag(phone: Phone, call: str, method: str, key: str, on: bool) -> bool:
    """Calls imsd's ``method`` (SetMuted, SetRecording) on ``call``; whether its call list then shows ``key``."""
    flag = "true" if on else "false"
    await phone.run(f"sudo busctl call {IMSD} {method} sb {shlex.quote(call)} {flag}")
    # imsd takes the change on its engine thread; the list follows within a moment.
    with anyio.move_on_after(3):
        while True:
            listed = json.loads(
                await phone.text(f"sudo busctl --json=short call {IMSD} GetCalls")
            )
            for entry in listed["data"][0]:
                if entry["uni"]["data"] == call and entry[key]["data"] == on:
                    return True
            await anyio.sleep(0.2)
    return False


async def set_muted(phone: Phone, call: str, muted: bool) -> bool:
    return await set_flag(phone, call, "SetMuted", "muted", muted)


def samples_of(wav: bytes) -> tuple[int, np.ndarray]:
    """The rate and the samples, one column per channel."""
    with wave.open(io.BytesIO(wav)) as file:
        rate, count = file.getframerate(), file.getnchannels()
        frames = np.frombuffer(file.readframes(file.getnframes()), "<i2")
    return rate, frames.reshape(-1, count)


def rms(wav: bytes, channel: int, start: float, end: float) -> float:
    rate, samples = samples_of(wav)
    part = samples[max(0, round(start * rate)) : round(end * rate), channel].astype(
        float
    )
    return float(np.sqrt(np.mean(part**2))) if len(part) else 0.0


def longest_zero_run(wav: bytes, channel: int) -> float:
    """Seconds of the longest run of exact zeros: a muted microphone, as recorded."""
    rate, samples = samples_of(wav)
    zero = np.concatenate(([0], (samples[:, channel] == 0).astype(np.int8), [0]))
    edges = np.flatnonzero(np.diff(zero))
    runs = edges[1::2] - edges[::2]
    return float(runs.max()) / rate if len(runs) else 0.0


async def recording_helper(phone: Phone) -> dict[str, object]:
    """The running recording helper's user and what each of its descriptors is."""
    for line in (await phone.text("ps -eo pid=,user:32=,args=")).splitlines():
        pid, user, args = line.split(None, 2)
        if " --record " in f" {args} ":
            listing = await phone.text(
                f"sudo find /proc/{pid}/fd -mindepth 1 -printf '%f %l\\n'"
            )
            fds = dict(entry.split(" ", 1) for entry in listing.splitlines())
            return {
                "user": user,
                "fds": {int(fd): target for fd, target in fds.items()},
            }
    return {}


def helper_confined(helper: dict[str, object]) -> bool:
    """The helper runs as the session user and holds only its pipe, /dev/null and its file."""
    fds = helper.get("fds")
    if helper.get("user") != "lillecarl" or not isinstance(fds, dict):
        return False
    return (
        str(fds.get(0, "")).startswith("pipe:")
        and fds.get(1) == fds.get(2) == "/dev/null"
        and set(fds) == {0, 1, 2, 3}
        and str(fds[3]).startswith(f"{RECORDINGS}/")
    )


async def tap(phone: Phone, point: tuple[float, float]) -> None:
    await wake(phone)
    await press(phone, *point)


async def incoming(
    phone: Phone, twilio: Twilio, to: str, caller: str
) -> tuple[str, str]:
    """Places the call; the Twilio call SID and imsd's call id once the FP4 rings."""
    async with phone.stream("journalctl -u imsd -f -n0 -o cat") as lines:
        sid = await twilio.call(to, caller)
        with anyio.fail_after(RING_TIMEOUT + 15):
            async for line in lines:
                if found := INCOMING.search(line):
                    return sid, found["call"]
    raise RuntimeError("the imsd journal ended before the call came in")


async def call_test(
    phone: Phone, to: str = FP4_NUMBER, caller: str = CALLER_ID, record: bool = False
) -> dict[str, object]:
    await phone.run(domicile("lock"))
    desk = await status(phone, Desk.USER)
    if not desk or not desk["locked"]:
        raise RuntimeError(f"the desk did not lock: {desk}")
    tools = await build_tools()
    await phone.push(await speech(tools, PHRASE), PHRASE_PATH)
    await phone.run(f"chmod 644 {PHRASE_PATH}")
    since = (await phone.text("date '+%Y-%m-%d %H:%M:%S'")).strip()
    account = await secret("TWILIO_ACCOUNT_SID")
    auth = (await secret("TWILIO_API_KEY"), await secret("TWILIO_API_SECRET"))
    steps: list[Step] = []

    async def step(name: str, want: str, point: tuple[float, float] | None) -> None:
        if point is not None:
            await tap(phone, point)
        route = await settled(phone, want)
        steps.append(Step(name, route, getattr(route, want) and not route.mic_muted))
        sys.stderr.write(f"fp4: {name}: {route}\n")

    async with httpx.AsyncClient(auth=auth, timeout=30) as http:
        twilio = Twilio(http, account)
        sid, call = await incoming(phone, twilio, to, caller)
        sys.stderr.write(f"fp4: {call} rings, Twilio {sid}\n")
        # before the answer: the leg starts with the recording on
        recorded = record and await set_flag(
            phone, call, "SetRecording", "recording", True
        )
        await anyio.sleep(1.5)
        answered = time.monotonic()
        await step("answered", "earpiece", ANSWER)
        helper = await recording_helper(phone) if record else {}
        await step("speaker on", "speaker", SPEAKER)
        start, end = await speak(phone)
        muted = await set_muted(phone, call, True)
        muted_start, muted_end = await speak(phone)
        unmuted = await set_muted(phone, call, False)
        await step("speaker off", "earpiece", SPEAKER)
        stopped = record and await set_flag(
            phone, call, "SetRecording", "recording", False
        )
        recording_end = time.monotonic()
        await step("hung up", "speaker", HANG_UP)
        ended = await twilio.ended(sid)
        recording = await twilio.recording(sid)

    log = await phone.text(
        f"journalctl -u imsd --since {shlex.quote(since)} -o cat --no-pager"
    )
    media = media_of(log)
    window = (start - answered - PHRASE_MARGIN, end - answered + PHRASE_MARGIN)
    loud = loudness(recording, *window)
    # The recording lags the answer tap by up to PHRASE_MARGIN: this window
    # stays inside the muted span, which began before muted_start and ended
    # after muted_end (measured: a flat 8.2 RMS there, the room 100 after).
    muted_window = (muted_start - answered, muted_end - answered - PHRASE_MARGIN)
    loud_muted = loudness(recording, *muted_window)
    # The transcript is evidence for a reader, not a gate: whisper read the
    # digits in only 4 of 10 good calls through loudspeaker, microphone and AMR.
    heard = [
        await transcribe(tools, channel) for channel in channels(recording, *window)
    ]
    checks = {
        "route": all(s.ok for s in steps),
        "received sound": int(media.get("rx_played", 0)) > 0,
        "received digits": media.get("tones") == str(len(DIGITS)),
        "sent microphone": int(media.get("tx_mic", 0)) > 0,
        "phrase in recording": max(loud) > SPEECH_OVER_FLOOR,
        "mute listed": muted and unmuted,
        "muted uplink silent": loud_muted[0] < MUTED_UNDER_FLOOR,
        "media muted": "imsd-media: mic: muted" in log,
    }
    file: dict[str, object] = {}
    if record:
        newest = (await phone.text(f"ls -t {RECORDINGS}/*.wav | head -1")).strip()
        owner, mode = (
            await phone.text(f"stat -c '%U %a' {shlex.quote(newest)}")
        ).split()
        folder = (await phone.text(f"stat -c %a {RECORDINGS}")).strip()
        wav = await phone.pull(newest)
        rate, samples = samples_of(wav)
        length = len(samples) / rate
        file = {
            "path": newest,
            "owner": owner,
            "mode": mode,
            "folder mode": folder,
            "channels": samples.shape[1],
            "rate": rate,
            "seconds": round(length, 1),
            "expected seconds": round(recording_end - answered, 1),
            "longest silence 0": round(longest_zero_run(wav, 0), 1),
            "phrase rms 0": round(rms(wav, 0, *window), 1),
            "tones rms 1": round(rms(wav, 1, 0, start - answered), 1),
            "helper": helper,
        }
        checks |= {
            "recording listed": recorded and stopped,
            "recording file": (owner, mode, folder, samples.shape[1])
            == ("lillecarl", "600", "700", 2)
            and rate in (8000, 16000),
            "recording length": abs(length - (recording_end - answered)) < 1.5,
            "recorded phrase": rms(wav, 0, *window) > RECORDED_SOUND,
            "recorded mute": longest_zero_run(wav, 0) >= muted_end - muted_start - 1.0,
            "recorded far end": rms(wav, 1, 0, start - answered) > RECORDED_SOUND,
            "helper as the user": helper_confined(helper),
        }
    return {
        "passed": all(checks.values()),
        "checks": checks,
        "recording": file,
        "call": call,
        "twilio": {
            "sid": sid,
            "status": ended["status"],
            "duration": ended.get("duration"),
        },
        "steps": [asdict(s) for s in steps],
        "media": media,
        "window": [round(x, 1) for x in window],
        "loudness": [round(x, 1) for x in loud],
        "muted window": [round(x, 1) for x in muted_window],
        "muted loudness": [round(x, 1) for x in loud_muted],
        "heard": heard,
        "digits heard": any(
            digits_match(PHRASE_DIGITS, digits_heard(t)) for t in heard
        ),
    }
