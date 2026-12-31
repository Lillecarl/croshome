from __future__ import annotations

import array
import io
import json
import wave

from .call import (
    RECORDINGS,
    Route,
    channels,
    digits_heard,
    digits_match,
    helper_confined,
    longest_zero_run,
    loudness,
    media_of,
    rms,
    route_of,
)

AMP_ON = "numid=5,iface=MIXER,name='aw882xx_pa_switch_r'\n  ; type=ENUMERATED\n  : values=0\n"
AMP_OFF = AMP_ON.replace("values=0", "values=1")


def dump(profile: str, muted: bool) -> str:
    return json.dumps(
        [
            {"type": "PipeWire:Interface:Core", "info": {}},
            {
                "type": "PipeWire:Interface:Device",
                "info": {
                    "props": {"device.name": "alsa_card.platform-sound"},
                    "params": {"Profile": [{"name": profile, "description": "x"}]},
                },
            },
            {
                "type": "PipeWire:Interface:Node",
                "info": {
                    "props": {
                        "node.name": "alsa_input.platform-sound.HiFi__Mic__source"
                    },
                    "params": {"Props": [{"mute": muted}, {}]},
                },
            },
        ]
    )


def test_earpiece_route() -> None:
    route = route_of(dump("HiFi (Earpiece, Mic)", False), AMP_OFF)
    assert route == Route("HiFi (Earpiece, Mic)", amp_on=False, mic_muted=False)
    assert route.earpiece
    assert not route.speaker


def test_speaker_route_needs_the_amplifier() -> None:
    assert route_of(dump("HiFi (Mic, Speaker)", False), AMP_ON).speaker
    assert not route_of(dump("HiFi (Mic, Speaker)", False), AMP_OFF).speaker


def test_muted_microphone() -> None:
    assert route_of(dump("HiFi (Earpiece, Mic)", True), AMP_OFF).mic_muted


def test_last_media_summary() -> None:
    log = (
        "imsd-media: codec=AMR tx=1 tones=0\n"
        "imsd: call ims-call-3 ended: remote-hangup\n"
        "imsd-media: codec=AMR-WB tx=719 tx_mic=679 rx_played=234 tones=4 media_ended=false\n"
    )
    media = media_of(log)
    assert media["codec"] == "AMR-WB"
    assert media["tones"] == "4"
    assert media["tx_mic"] == "679"


def test_no_media_summary() -> None:
    assert media_of("imsd: incoming call ims-call-3 from +4600\n") == {}


def two_channel(left: list[int], right: list[int], rate: int = 8000) -> bytes:
    frames = array.array(
        "h", (s for pair in zip(left, right, strict=True) for s in pair)
    )
    out = io.BytesIO()
    with wave.open(out, "wb") as file:
        file.setnchannels(2)
        file.setsampwidth(2)
        file.setframerate(rate)
        file.writeframes(frames.tobytes())
    return out.getvalue()


def samples(wav: bytes) -> tuple[int, list[int]]:
    with wave.open(io.BytesIO(wav)) as file:
        assert file.getnchannels() == 1
        return file.getframerate(), array.array(
            "h", file.readframes(file.getnframes())
        ).tolist()


def test_each_channel_becomes_its_own_wav() -> None:
    left, right = channels(two_channel([1, 2, 3], [-1, -2, -3]), rate=8000)
    assert samples(left) == (8000, [1, 2, 3])
    assert samples(right) == (8000, [-1, -2, -3])


def test_channels_are_cut_and_resampled() -> None:
    ramp = list(range(0, 800, 10))  # 80 samples: 10 ms at 8 kHz
    (left, _) = channels(two_channel(ramp, ramp), start=0.0025, end=0.005, rate=16000)
    rate, got = samples(left)
    assert rate == 16000
    # 2.5 ms to 5 ms is samples 20..39 at 8 kHz, twice as many at 16 kHz, halfway values between.
    assert got[:4] == [200, 205, 210, 215]
    assert len(got) == 40


def test_digits_match_allows_one_lost_digit() -> None:
    assert digits_match("7492", "7492")
    assert digits_match("7492", "492")
    assert digits_match("7492", "17492")
    assert not digits_match("7492", "42")
    assert not digits_match("7492", "2947")


def test_digits_as_numerals_or_words() -> None:
    assert digits_heard("F-O Microphone Test 7 4 9 2") == "7492"
    assert digits_heard("Fairphone microphone test. Seven, four, nine, two.") == "7492"
    assert digits_heard("Testsamtal.") == ""


def test_loudness_finds_speech_over_the_call_floor() -> None:
    quiet = [100 if n % 2 else -100 for n in range(8000 * 10)]
    loud = list(quiet)
    for n in range(8000 * 4, 8000 * 6):
        loud[n] = 3000 if n % 2 else -3000
    fp4, twilio = loudness(two_channel(loud, quiet), 4.0, 6.0)
    assert fp4 > 20
    assert twilio == 1.0


def test_longest_zero_run_finds_a_muted_span() -> None:
    sound = [100 if n % 2 else -100 for n in range(8000 * 10)]
    for n in range(8000 * 3, 8000 * 7):
        sound[n] = 0
    sound[8000 * 8] = 0
    wav = two_channel(sound, [0] * len(sound))
    assert longest_zero_run(wav, 0) == 4.0
    assert longest_zero_run(wav, 1) == 10.0


def test_rms_of_a_window() -> None:
    sound = [0] * (8000 * 4)
    for n in range(8000, 8000 * 2):
        sound[n] = 1000 if n % 2 else -1000
    wav = two_channel(sound, sound)
    assert rms(wav, 0, 1.0, 2.0) == 1000.0
    assert rms(wav, 1, 2.0, 4.0) == 0.0


def test_helper_confined_to_its_pipe_and_file() -> None:
    fds = {0: "pipe:[123]", 1: "/dev/null", 2: "/dev/null", 3: f"{RECORDINGS}/x.wav"}
    assert helper_confined({"user": "lillecarl", "fds": fds})
    assert not helper_confined({"user": "root", "fds": fds})
    assert not helper_confined({"user": "lillecarl", "fds": fds | {4: "socket:[9]"}})
    assert not helper_confined({"user": "lillecarl", "fds": fds | {1: "pipe:[7]"}})
    assert not helper_confined({})
