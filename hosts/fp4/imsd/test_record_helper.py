"""The recording helper, ``imsd-media --record``, run as the build user.

The check phase runs this with ``IMSD_MEDIA`` naming the built binary.
"""

from __future__ import annotations

import math
import os
import pathlib
import signal
import stat
import subprocess
import time
import wave
from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from pathlib import Path

RATE = 8000
NAME = "20261231-201500-+46736330876"
OPEN, SPACE = 10, 11


def frames(seconds: int) -> bytes:
    """Stereo s16: channel 0 counts up, channel 1 counts down."""
    out = bytearray()
    for i in range(RATE * seconds):
        out += (i % 30000).to_bytes(2, "little", signed=True)
        out += (-(i % 30000)).to_bytes(2, "little", signed=True)
    return bytes(out)


def record(
    home: Path, data: bytes, name: str = NAME, floor: str = "0"
) -> subprocess.CompletedProcess[bytes]:
    env = {"HOME": str(home), "RECORD_FLOOR_MB": floor, "PATH": os.environ["PATH"]}
    return subprocess.run(
        [os.environ["IMSD_MEDIA"], "--record", name, str(RATE)],
        input=data,
        env=env,
        capture_output=True,
        check=False,
        timeout=30,
    )


def calls(home: Path) -> Path:
    return home / "Recordings" / "Calls"


def test_writes_a_wav_the_user_alone_reads(tmp_path: Path) -> None:
    data = frames(2)
    assert record(tmp_path, data).returncode == 0
    path = calls(tmp_path) / f"{NAME}.wav"
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert stat.S_IMODE(calls(tmp_path).stat().st_mode) == 0o700
    assert stat.S_IMODE((tmp_path / "Recordings").stat().st_mode) == 0o700
    with wave.open(str(path)) as wav:
        assert (wav.getnchannels(), wav.getsampwidth(), wav.getframerate()) == (
            2,
            2,
            RATE,
        )
        assert wav.getnframes() == RATE * 2
        assert wav.readframes(wav.getnframes()) == data


def test_an_existing_name_gets_the_next_number(tmp_path: Path) -> None:
    calls(tmp_path).mkdir(parents=True)
    (calls(tmp_path) / f"{NAME}.wav").write_bytes(b"earlier")
    assert record(tmp_path, frames(1)).returncode == 0
    assert (calls(tmp_path) / f"{NAME}.wav").read_bytes() == b"earlier"
    assert (calls(tmp_path) / f"{NAME}-2.wav").stat().st_size == 44 + RATE * 4


def test_nine_taken_names_give_up(tmp_path: Path) -> None:
    calls(tmp_path).mkdir(parents=True)
    (calls(tmp_path) / f"{NAME}.wav").write_bytes(b"")
    for n in range(2, 10):
        (calls(tmp_path) / f"{NAME}-{n}.wav").write_bytes(b"")
    assert record(tmp_path, frames(1)).returncode == OPEN


def test_a_home_it_cannot_write_gives_up(tmp_path: Path) -> None:
    tmp_path.chmod(0o500)
    try:
        assert record(tmp_path, frames(1)).returncode == OPEN
    finally:
        tmp_path.chmod(0o700)


def test_too_little_space_gives_up(tmp_path: Path) -> None:
    assert record(tmp_path, frames(1), floor=str(10**12)).returncode == SPACE
    assert not list(calls(tmp_path).iterdir())


@pytest.mark.parametrize("name", ["../escape", "a b", "x/y", ""])
def test_a_name_imsd_never_makes_is_refused(tmp_path: Path, name: str) -> None:
    assert record(tmp_path, frames(1), name=name).returncode == OPEN
    assert not (tmp_path / "escape.wav").exists()


def sine(seconds: float) -> bytes:
    """Mono s16 at RATE, loud: the microphone's stand-in."""
    count = int(RATE * seconds)
    return b"".join(
        int(8000 * math.sin(2 * math.pi * 440 * i / RATE)).to_bytes(
            2, "little", signed=True
        )
        for i in range(count)
    )


def leg(
    home: Path, mic: Path, seconds: int, record: str = f"1 {NAME}"
) -> tuple[subprocess.Popen[bytes], int]:
    """imsd-media as imsd starts it, minus the network peer: G.711, the mic
    from a file, no playback. Its stdin stays open: EOF there means off.
    Returns it and the read end of its status pipe."""
    mic.write_bytes(sine(seconds))
    read, write = os.pipe()
    env = {
        "HOME": str(home),
        "PATH": os.environ["PATH"],
        "CODEC": "PCMU",
        "MIC": "1",
        "MIC_SRC": str(mic),
        "PLAY": "0",
        "GAIN": "1.0",
        "RECORD": record,
        "STATUS_FD": str(write),
        "RECORD_FLOOR_MB": "0",
    }
    proc = subprocess.Popen(
        [
            os.environ["IMSD_MEDIA"],
            "127.0.0.1",
            "40000",
            "127.0.0.1",
            "40002",
            "0",
            str(seconds),
            str(home / "leg"),
        ],
        stdin=subprocess.PIPE,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        env=env,
        pass_fds=(write,),
    )
    os.close(write)
    return proc, read


def status_lines(read: int) -> list[str]:
    with os.fdopen(read, "rb") as pipe:
        return pipe.read().decode().splitlines()


def helper_of(parent: int) -> int:
    """The pid of ``parent``'s recording helper, once it runs."""
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        for proc in pathlib.Path("/proc").iterdir():
            if not proc.name.isdigit():
                continue
            try:
                stat_line = (proc / "stat").read_text()
                args = (proc / "cmdline").read_bytes().split(b"\0")
            except OSError:
                continue
            ppid = int(stat_line.rsplit(")", 1)[1].split()[1])
            if ppid == parent and b"--record" in args:
                return int(proc.name)
        time.sleep(0.1)
    raise AssertionError("no recording helper started")


def test_a_leg_records_both_channels(tmp_path: Path) -> None:
    proc, read = leg(tmp_path, tmp_path / "mic.raw", 4)
    assert proc.wait(timeout=20) == 0
    assert status_lines(read) == []
    with wave.open(str(calls(tmp_path) / f"{NAME}.wav")) as wav:
        assert (wav.getnchannels(), wav.getframerate()) == (2, RATE)
        assert 2.5 <= wav.getnframes() / RATE <= 4.5
        frames = wav.readframes(wav.getnframes())
    mine = [
        int.from_bytes(frames[i : i + 2], "little", signed=True)
        for i in range(0, len(frames), 4)
    ]
    theirs = [
        int.from_bytes(frames[i + 2 : i + 4], "little", signed=True)
        for i in range(0, len(frames), 4)
    ]
    assert max(abs(s) for s in mine) > 4000
    assert not any(theirs)


def test_a_stop_line_ends_the_file(tmp_path: Path) -> None:
    proc, read = leg(tmp_path, tmp_path / "mic.raw", 4)
    time.sleep(1.5)
    assert proc.stdin is not None
    proc.stdin.write(b"record 2 off\n")
    proc.stdin.flush()
    assert proc.wait(timeout=20) == 0
    assert status_lines(read) == []
    with wave.open(str(calls(tmp_path) / f"{NAME}.wav")) as wav:
        assert wav.getnframes() / RATE < 2.0


def test_a_home_it_cannot_write_is_told_back(tmp_path: Path) -> None:
    home = tmp_path / "home"
    home.mkdir(mode=0o500)
    proc, read = leg(home, tmp_path / "mic.raw", 2)
    try:
        assert proc.wait(timeout=20) == 0
        assert status_lines(read) == ["record 1 off open"]
    finally:
        home.chmod(0o700)


def test_a_stopped_helper_is_told_back_within_seconds(tmp_path: Path) -> None:
    proc, read = leg(tmp_path, tmp_path / "mic.raw", 10)
    helper = helper_of(proc.pid)
    os.kill(helper, signal.SIGSTOP)
    stopped = time.monotonic()
    os.set_blocking(read, True)
    line = os.read(read, 256).decode()
    took = time.monotonic() - stopped
    assert line == "record 1 off stalled\n"
    # 64 KiB of pipe is 2 s at 8 kHz stereo, then 2 s of refused writes
    assert took < 6, took
    proc.wait(timeout=20)
    os.close(read)


def test_selftest() -> None:
    result = subprocess.run(
        [os.environ["IMSD_MEDIA"], "--selftest"],
        capture_output=True,
        check=False,
        timeout=120,
    )
    assert result.returncode == 0, result.stderr.decode()
