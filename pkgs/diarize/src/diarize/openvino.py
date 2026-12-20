from __future__ import annotations

from typing import TYPE_CHECKING, Final

import openvino as ov
import torch

if TYPE_CHECKING:
    from collections.abc import Callable

    from pyannote.audio import Pipeline

# The GPU plugin wants static shapes: a dynamic batch dimension hung an Arc A380
# (i915 wedged, 2026-12-20). Every call is padded up to this batch.
BATCH: Final = 32


class _Plain(torch.nn.Module):
    """Hides a Lightning module from tracing, which trips on its `trainer`."""

    def __init__(self, inner: torch.nn.Module) -> None:
        super().__init__()
        self.inner = inner

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        return self.inner(x)


class _Trunk(torch.nn.Module):
    """The ResNet part of WeSpeaker: fbank in, frame embeddings out."""

    def __init__(self, resnet: torch.nn.Module) -> None:
        super().__init__()
        self.resnet = resnet

    def forward(self, fbank: torch.Tensor) -> torch.Tensor:
        return self.resnet.forward_frames(fbank)


def _runner(compiled: ov.CompiledModel) -> Callable[[torch.Tensor], torch.Tensor]:
    request = compiled.create_infer_request()
    output = compiled.output(0)

    def run(x: torch.Tensor) -> torch.Tensor:
        n = x.shape[0]
        if n > BATCH:
            return torch.cat([run(part) for part in x.split(BATCH)])
        padded = torch.zeros((BATCH, *x.shape[1:]), dtype=torch.float32)
        padded[:n] = x
        result = request.infer([padded.numpy()])
        return torch.from_numpy(result[output][:n].copy())

    return run


def offload(pipeline: Pipeline, device: str, precision: str) -> None:
    """Moves the segmentation model and the embedding ResNet onto an OpenVINO device.

    Fbank extraction, pooling and clustering stay in torch on the CPU: they are
    cheap, and fbank uses ops OpenVINO does not convert.
    """
    core = ov.Core()
    config = {"INFERENCE_PRECISION_HINT": precision}

    seg = pipeline._segmentation.model.eval()
    emb = pipeline._embedding.model_.eval()
    # Lightning's escape hatch: its `trainer` property raises outside a Trainer,
    # and tracing reads every attribute.
    seg._jit_is_scripting = True

    samples = int(seg.specifications.duration * seg.hparams.sample_rate)
    with torch.inference_mode(False), torch.no_grad():
        example = torch.zeros(BATCH, 1, samples)
        seg_ir = ov.convert_model(_Plain(seg).eval(), example_input=example)
        fbank = emb.compute_fbank(example)
        trunk_ir = ov.convert_model(_Trunk(emb.resnet).eval(), example_input=fbank)

    seg_run = _runner(core.compile_model(seg_ir, device, config))
    trunk_run = _runner(core.compile_model(trunk_ir, device, config))
    resnet = emb.resnet

    def emb_forward(
        waveforms: torch.Tensor, weights: torch.Tensor | None = None
    ) -> torch.Tensor:
        frames = trunk_run(emb.compute_fbank(waveforms))
        return resnet.forward_embedding(frames, weights=weights)

    seg.forward = seg_run
    emb.forward = emb_forward


def device_name(device: str) -> str:
    return str(ov.Core().get_property(device, "FULL_DEVICE_NAME"))
