"""Feed a PipeWire camera into a v4l2loopback device while someone reads it.

The FP4's sensors give raw Bayer frames that only libcamera turns into
pictures, so Android's external camera HAL cannot use them. This holds the
loopback's output side and streams the camera from PipeWire only while a
reader streams: the software ISP debayers on the CPU, and a constant stream
heats the phone. PipeWire, not libcamera directly: WirePlumber is the one
libcamera user, and CAMSS streams one camera at a time, so a second
libcamera user breaks WirePlumber's camera list.

The frames are MJPEG: Waydroid's external camera HAL lists no camera that
offers only YUYV ("trimSupportedFormats: input format list is empty").
"""

from __future__ import annotations

import argparse
import fcntl
import os
import re
import select
import struct
import subprocess
import sys
from dataclasses import dataclass, field
from typing import Final

# <linux/videodev2.h> on a 64-bit kernel: struct v4l2_format is 208 bytes,
# v4l2_streamparm 204, v4l2_event_subscription 32, v4l2_event 136.
VIDIOC_S_FMT: Final = 0xC0D05605
VIDIOC_S_PARM: Final = 0xC0CC5616
VIDIOC_SUBSCRIBE_EVENT: Final = 0x4020565A
VIDIOC_DQEVENT: Final = 0x80885659
V4L2_BUF_TYPE_VIDEO_OUTPUT: Final = 2
V4L2_FIELD_NONE: Final = 1
V4L2_COLORSPACE_JPEG: Final = 7
V4L2_EVENT_SUB_FL_SEND_INITIAL: Final = 1
# v4l2loopback.c: V4L2_EVENT_PRIVATE_START + 0x08E00000 + 1. Its payload is
# a u32 that is 1 while a reader streams, 0 when none does.
V4L2_EVENT_PRI_CLIENT_USAGE: Final = 0x08000000 + 0x08E00000 + 1
MJPG: Final = int.from_bytes(b"MJPG", "little")

CONTENT_LENGTH: Final = re.compile(rb"Content-Length: *(\d+)", re.IGNORECASE)


@dataclass(frozen=True, slots=True)
class Feed:
    device: str
    camera: str
    width: int
    height: int
    fps: int
    # Android's external camera HAL gives every camera the same sensor
    # orientation (90, for the back sensors). The front sensor needs a turn
    # the other way, so its frames arrive turned 180 degrees.
    rotate: bool = False

    @property
    def buffer_size(self) -> int:
        # A JPEG frame of the camera's pictures stays well under this.
        return self.width * self.height * 2

    def caps(self) -> str:
        return f"video/x-raw,width={self.width},height={self.height}"


@dataclass(slots=True)
class Multipart:
    """Splits multipartmux's stream into its parts' bodies."""

    pending: bytearray = field(default_factory=bytearray)

    def frames(self, chunk: bytes) -> list[bytes]:
        self.pending += chunk
        found: list[bytes] = []
        while True:
            end = self.pending.find(b"\r\n\r\n")
            if end < 0:
                return found
            length = CONTENT_LENGTH.search(self.pending, 0, end)
            if length is None:
                raise RuntimeError("a multipart header has no Content-Length")
            start = end + 4
            stop = start + int(length.group(1))
            if len(self.pending) < stop:
                return found
            found.append(bytes(self.pending[start:stop]))
            del self.pending[:stop]


def set_output_format(fd: int, feed: Feed) -> None:
    pix = struct.pack(
        "12I",
        feed.width,
        feed.height,
        MJPG,
        V4L2_FIELD_NONE,
        0,
        feed.buffer_size,
        V4L2_COLORSPACE_JPEG,
        0,
        0,
        0,
        0,
        0,
    )
    fmt = bytearray(208)
    struct.pack_into("I", fmt, 0, V4L2_BUF_TYPE_VIDEO_OUTPUT)
    fmt[8 : 8 + len(pix)] = pix
    fcntl.ioctl(fd, VIDIOC_S_FMT, fmt)
    # v4l2_outputparm: capability, outputmode, timeperframe, ...
    parm = bytearray(204)
    struct.pack_into("I4xIII", parm, 0, V4L2_BUF_TYPE_VIDEO_OUTPUT, 0, 1, feed.fps)
    fcntl.ioctl(fd, VIDIOC_S_PARM, parm)


def subscribe_usage(fd: int) -> None:
    sub = struct.pack(
        "3I5I",
        V4L2_EVENT_PRI_CLIENT_USAGE,
        0,
        V4L2_EVENT_SUB_FL_SEND_INITIAL,
        0,
        0,
        0,
        0,
        0,
    )
    fcntl.ioctl(fd, VIDIOC_SUBSCRIBE_EVENT, sub)


def next_usage(fd: int) -> bool:
    event = bytearray(136)
    fcntl.ioctl(fd, VIDIOC_DQEVENT, event)
    kind, count = struct.unpack_from("I4xI", event, 0)
    if kind != V4L2_EVENT_PRI_CLIENT_USAGE:
        raise RuntimeError(f"unexpected v4l2 event {kind:#x}")
    return count != 0


def encode(feed: Feed, source: list[str]) -> list[str]:
    return [
        "gst-launch-1.0",
        "--quiet",
        *source,
        "!",
        *(["videoflip", "method=rotate-180", "!"] if feed.rotate else []),
        # Not videorate: after libcamerasrc it crashed gst-launch with
        # SIGSEGV (GStreamer 1.28.4, libcamera 0.7.0, measured on the FP4).
        "videoconvert",
        "!",
        # Without it jpegenc keeps PipeWire's RGB and writes an RGB JPEG,
        # which the HAL's libyuv decoder refuses ("Convert V4L2 frame to
        # YU12 failed").
        "video/x-raw,format=I420",
        "!",
        "jpegenc",
        "!",
        "multipartmux",
        "!",
        "fdsink",
        "fd=1",
    ]


def placeholder(feed: Feed) -> bytes:
    """One black frame, so a reader finds the format before the camera runs."""
    stream = subprocess.run(
        encode(
            feed,
            [
                "videotestsrc",
                "num-buffers=1",
                "pattern=black",
                "!",
                f"{feed.caps()},framerate={feed.fps}/1",
            ],
        ),
        stdout=subprocess.PIPE,
        check=True,
    ).stdout
    frames = Multipart().frames(stream)
    if not frames:
        raise RuntimeError("the placeholder pipeline gave no frame")
    return frames[0]


def start_pipeline(feed: Feed) -> subprocess.Popen[bytes]:
    return subprocess.Popen(
        encode(
            feed,
            [
                "pipewiresrc",
                f"target-object={feed.camera}",
                "!",
                # The software ISP then makes frames this size itself:
                # measured on the FP4, scaling its full-size frames took
                # ~130 % CPU, this ~90 %.
                feed.caps(),
            ],
        ),
        stdout=subprocess.PIPE,
        # A system unit runs this as the seat user, so systemd sets no
        # XDG_RUNTIME_DIR, and its %U names the manager's uid, not User=.
        env={**os.environ, "XDG_RUNTIME_DIR": f"/run/user/{os.getuid()}"},
    )


def stop_pipeline(pipeline: subprocess.Popen[bytes]) -> None:
    pipeline.terminate()
    try:
        pipeline.wait(timeout=5)
    except subprocess.TimeoutExpired:
        pipeline.kill()
        pipeline.wait()
    if pipeline.stdout is not None:
        pipeline.stdout.close()


def run(feed: Feed) -> None:
    fd = os.open(feed.device, os.O_RDWR)
    set_output_format(fd, feed)
    # The first write claims the output side, so readers find the format.
    os.write(fd, placeholder(feed))
    subscribe_usage(fd)

    poller = select.poll()
    poller.register(fd, select.POLLPRI)
    pipeline: subprocess.Popen[bytes] | None = None
    parts = Multipart()
    while True:
        for ready, _mask in poller.poll():
            if ready == fd:
                reading = next_usage(fd)
                print(f"reader {'streams' if reading else 'stopped'}", file=sys.stderr)
                if reading and pipeline is None:
                    pipeline = start_pipeline(feed)
                    if pipeline.stdout is None:
                        raise RuntimeError("the pipeline has no stdout")
                    poller.register(pipeline.stdout.fileno(), select.POLLIN)
                    parts = Multipart()
                elif not reading and pipeline is not None:
                    if pipeline.stdout is not None:
                        poller.unregister(pipeline.stdout.fileno())
                    stop_pipeline(pipeline)
                    pipeline = None
            elif (
                pipeline is not None
                and pipeline.stdout is not None
                and ready == pipeline.stdout.fileno()
            ):
                chunk = os.read(ready, 1 << 20)
                if chunk == b"":
                    poller.unregister(ready)
                    code = pipeline.wait()
                    pipeline.stdout.close()
                    raise RuntimeError(f"the camera pipeline ended with status {code}")
                for frame in parts.frames(chunk):
                    os.write(fd, frame)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--device", required=True, help="the v4l2loopback node, such as /dev/video42"
    )
    parser.add_argument(
        "--camera", required=True, help="the camera's PipeWire node.name"
    )
    parser.add_argument("--width", type=int, default=1280)
    parser.add_argument("--height", type=int, default=720)
    parser.add_argument("--fps", type=int, default=30)
    parser.add_argument(
        "--rotate", action="store_true", help="turn the frames 180 degrees"
    )
    args = parser.parse_args()
    run(
        Feed(
            device=args.device,
            camera=args.camera,
            width=args.width,
            height=args.height,
            fps=args.fps,
            rotate=args.rotate,
        )
    )


if __name__ == "__main__":
    main()
