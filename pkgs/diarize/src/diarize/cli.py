from __future__ import annotations

import argparse
import json
import sys
import time
from dataclasses import asdict, dataclass
from enum import StrEnum
from pathlib import Path
from typing import Final

import torch
import torchaudio
from pyannote.audio import Pipeline

MODEL: Final = "pyannote/speaker-diarization-community-1"


class Backend(StrEnum):
    CUDA = "cuda"
    OPENVINO = "openvino"


@dataclass(frozen=True, slots=True)
class Turn:
    start: float
    end: float
    speaker: str


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="diarize", description="Who speaks when, as JSON on stdout."
    )
    parser.add_argument("audio", type=Path)
    parser.add_argument("--backend", type=Backend, choices=list(Backend), required=True)
    parser.add_argument(
        "--model", default=MODEL, help="Hugging Face id or local directory"
    )
    parser.add_argument(
        "--ov-device", default="GPU", help="OpenVINO device (openvino backend)"
    )
    parser.add_argument("--precision", default="f16", choices=["f16", "f32"])
    parser.add_argument(
        "-v", "--verbose", action="store_true", help="timings on stderr"
    )
    return parser


def _log(verbose: bool, message: str) -> None:
    if verbose:
        print(message, file=sys.stderr)


def main() -> None:
    args = _parser().parse_args()
    pipeline = Pipeline.from_pretrained(args.model)
    if pipeline is None:
        raise SystemExit(
            f"diarize: cannot load {args.model}; accept its terms on Hugging Face"
        )

    started = time.monotonic()
    match args.backend:
        case Backend.CUDA:
            if not torch.cuda.is_available():
                raise SystemExit("diarize: torch sees no CUDA device")
            pipeline.to(torch.device("cuda"))
            name = torch.cuda.get_device_name()
        case Backend.OPENVINO:
            # Only the openvino build ships openvino; the cuda build must not import it.
            from diarize import openvino

            openvino.offload(pipeline, args.ov_device, args.precision)
            name = openvino.device_name(args.ov_device)
        case _:
            raise SystemExit(f"diarize: unknown backend {args.backend}")
    _log(args.verbose, f"device: {name}, setup {time.monotonic() - started:.1f}s")

    waveform, rate = torchaudio.load(str(args.audio))
    seconds = waveform.shape[1] / rate
    started = time.monotonic()
    output = pipeline({"waveform": waveform, "sample_rate": rate})
    took = time.monotonic() - started

    turns = [
        Turn(round(segment.start, 2), round(segment.end, 2), speaker)
        for segment, speaker in output.speaker_diarization
    ]
    json.dump({"turns": [asdict(t) for t in turns]}, sys.stdout, indent=1)
    print()
    speakers = len({t.speaker for t in turns})
    _log(
        args.verbose,
        f"audio {seconds:.0f}s in {took:.1f}s ({seconds / took:.1f}x realtime), "
        f"{speakers} speakers, {len(turns)} turns",
    )
