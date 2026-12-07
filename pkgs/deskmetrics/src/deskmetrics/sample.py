"""One reading of a metric, and the Prometheus text format VictoriaMetrics imports."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class Sample:
    name: str
    value: float
    labels: tuple[tuple[str, str], ...] = ()


def labelled(name: str, value: float, **labels: str) -> Sample:
    return Sample(name, value, tuple(sorted(labels.items())))


def _escape(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")


def exposition(samples: list[Sample], milliseconds: int) -> str:
    """The samples as Prometheus text lines, each stamped with the moment read."""
    lines: list[str] = []
    for sample in samples:
        labels = ",".join(f'{key}="{_escape(value)}"' for key, value in sample.labels)
        lines.append(f"{sample.name}{{{labels}}} {sample.value!r} {milliseconds}")
    return "\n".join(lines) + "\n"
