"""The service's settings: JSON, written by the NixOS module from Nix.

The chassis has no airflow zones: every fan moves the same air. So the unit
is a fan, one or more PWM channels always driven at one duty, and each fan
lists every sensor it answers to. Case fans answer to the hottest part and
to the case air; the CPU fan to the CPU.

Source addresses, in `Sensor.source`, `Predict.power` and `Predict.inlet`:

- `hwmon:<chip>/<label>`: a temperature by hwmon chip name and label. The
  label is `tempN` where the driver gives none. Several chips with one name
  (drivetemp) give the hottest of them.
- `gpu:<pci>`: an NVIDIA GPU's temperature over NVML, as `gpu:0000:09:00.0`.
- `gpu-power:<pci>`: the same GPU's power in watts.
- `rapl:<zone>`: package power in watts from a powercap zone's energy
  counter, as `rapl:package-0`. Root only.
- `hwmon-energy:<chip>/<n>`: power from an hwmon `energyN_input`, as
  `hwmon-energy:i915/1`.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from pathlib import Path

Curve = tuple[tuple[float, float], ...]


@dataclass(frozen=True, slots=True)
class Predict:
    """Feed-forward from power, through a one-node thermal model.

    Steady state at a duty is `inlet + r_total(duty) · power`, `r_total` in
    K/W per duty. The time constant is `τ = r_total(duty) · capacity`, so
    `capacity` (J/K) says how long the fan has before a steady state above
    `target` arrives. `power` sums several sources (CPU, Arc, RTX for the
    case air); the ones unreadable this round count as 0. Each source is
    the lowest reading over `power_window`: the level held that long.

    CPU fan: the sensor is Tctl, the inlet the case air, the capacity the
    NH-U9S. Case fans: the sensor is the case air, the inlet the room, the
    capacity the air and sheet metal of the case.
    """

    power: tuple[str, ...]
    inlet: str
    target: float
    capacity: float
    r_total: Curve
    inlet_default: float = 35.0
    power_window: float = 30.0


@dataclass(frozen=True, slots=True)
class Sensor:
    """`curve` maps °C to duty %, linear between points, flat outside.

    At `crit` or above, every fan goes to `fail_duty`. A `required` sensor
    that cannot be read counts as `fail_duty`; an optional one asks for
    `missing` instead (the RTX 3060 is unreadable while the VM owns it,
    which is exactly when it is hot).
    """

    name: str
    source: str
    curve: Curve
    crit: float | None = None
    required: bool = True
    missing: float = 0.0
    predict: Predict | None = None
    smoothing: float | None = None
    """This sensor's own low-pass time constant in seconds; None takes the
    global one. Tctl jumps within seconds of a load step by the die-to-
    heatsink drop, which no fan speed changes (sg1-fan measured it), so the
    CPU fan follows Tctl through about the heatsink's own τ. `crit` always
    sees the raw reading."""

    @property
    def key(self) -> str:
        """Where the smoothed reading for this sensor lives."""
        return (
            self.source
            if self.smoothing is None
            else smoothed_key(self.source, self.smoothing)
        )


def smoothed_key(source: str, tau: float) -> str:
    return f"{source}~{tau:g}"


@dataclass(frozen=True, slots=True)
class Fan:
    """PWM channels driven at one duty, by hwmon number (`pwm2` is 2).

    `tach` maps a channel to the lowest RPM its fan may show while driven at
    `floor` or above; below it every fan goes to `fail_duty`. A channel with
    no tach (3-pin fan, empty header) is left out.

    Ramp: up at `up_rate` %/s, at once when a sensor is past its last curve
    point or the thermal model says `target` is less than `horizon` seconds
    away. Down only after every sensor has asked for less for `down_delay`
    seconds, judged `down_margin` °C hotter than measured, then at
    `down_rate` %/s. A fall smaller than `deadband` % is not made.

    `idle_stop`: at the floor, with no sensor asking for more even judged
    `down_margin` hotter, for `down_delay` seconds, the fan stops. It
    restarts when a sensor asks for more than the floor, kicked to at least
    `start` %, which must be at or above the duty the fan needs to start
    from a stop. The margin and the delay are the hysteresis.
    """

    name: str
    pwms: tuple[int, ...]
    sensors: tuple[Sensor, ...]
    floor: float = 30.0
    tach: dict[int, float] = field(default_factory=dict)
    up_rate: float = 1.0
    down_rate: float = 0.2
    down_delay: float = 60.0
    down_margin: float = 3.0
    deadband: float = 2.0
    horizon: float = 30.0
    idle_stop: bool = False
    start: float = 0.0


@dataclass(frozen=True, slots=True)
class Settings:
    fans: tuple[Fan, ...]
    chip: str = "nct6798"
    interval: float = 2.0
    smoothing: float = 10.0
    fail_duty: float = 100.0
    reassert: float = 30.0
    """Seconds between writes of an unchanged duty, which restores manual
    control if anything (firmware, another tool) took it back."""
    state_dir: str = "/run/pyfan"


class ConfigError(ValueError):
    pass


def _curve(points: list[list[float]], where: str, axis: str) -> Curve:
    curve = tuple((float(x), float(y)) for x, y in points)
    xs = [x for x, _ in curve]
    if not curve or xs != sorted(xs) or len(set(xs)) != len(xs):
        raise ConfigError(f"{where}: points must be strictly increasing in {axis}")
    return curve


def _predict(d: dict[str, Any], where: str) -> Predict:  # Any: parsed JSON
    power = d["power"]
    return Predict(
        power=(power,) if isinstance(power, str) else tuple(power),
        inlet=d["inlet"],
        target=float(d["target"]),
        capacity=float(d["capacity"]),
        r_total=_curve(d["r_total"], f"{where}.r_total", "duty"),
        inlet_default=float(d.get("inlet_default", 35.0)),
        power_window=float(d.get("power_window", 30.0)),
    )


def _sensor(d: dict[str, Any], fan: str) -> Sensor:  # Any: parsed JSON
    where = f"{fan}/{d['name']}"
    return Sensor(
        name=d["name"],
        source=d["source"],
        curve=_curve(d["curve"], f"{where}.curve", "°C"),
        crit=float(d["crit"]) if d.get("crit") is not None else None,
        required=bool(d.get("required", True)),
        missing=float(d.get("missing", 0.0)),
        predict=_predict(d["predict"], where) if d.get("predict") else None,
        smoothing=float(d["smoothing"]) if d.get("smoothing") is not None else None,
    )


_FAN_FLOATS = (
    "floor",
    "up_rate",
    "down_rate",
    "down_delay",
    "down_margin",
    "deadband",
    "horizon",
    "start",
)


def _fan(d: dict[str, Any]) -> Fan:  # Any: parsed JSON
    name = d["name"]
    return Fan(
        name=name,
        pwms=tuple(int(p) for p in d["pwms"]),
        sensors=tuple(_sensor(s, name) for s in d["sensors"]),
        tach={int(k): float(v) for k, v in d.get("tach", {}).items()},
        idle_stop=bool(d.get("idle_stop", False)),
        **{k: float(d[k]) for k in _FAN_FLOATS if k in d},
    )


def parse(
    d: dict[str, Any],
) -> Settings:  # Any: parsed JSON, checked field by field here
    fans = tuple(_fan(f) for f in d["fans"])
    claimed = [p for f in fans for p in f.pwms]
    if len(claimed) != len(set(claimed)):
        raise ConfigError(f"a PWM channel is in two fans: {sorted(claimed)}")
    if len({f.name for f in fans}) != len(fans):
        raise ConfigError("fan names must be unique")
    for f in fans:
        if not f.pwms or not f.sensors:
            raise ConfigError(f"{f.name}: needs at least one PWM and one sensor")
        if unknown := set(f.tach) - set(f.pwms):
            raise ConfigError(
                f"{f.name}: tach for channels it does not drive: {sorted(unknown)}"
            )
        if f.up_rate <= 0 or f.down_rate <= 0:
            raise ConfigError(f"{f.name}: rates must be positive")
        if f.idle_stop and f.floor <= 0:
            raise ConfigError(
                f"{f.name}: idle_stop needs a floor above 0, the duty it runs at"
            )
    base = Settings(fans=fans)
    return Settings(
        fans=fans,
        chip=str(d.get("chip", base.chip)),
        state_dir=str(d.get("state_dir", base.state_dir)),
        interval=float(d.get("interval", base.interval)),
        smoothing=float(d.get("smoothing", base.smoothing)),
        fail_duty=float(d.get("fail_duty", base.fail_duty)),
        reassert=float(d.get("reassert", base.reassert)),
    )


def load(path: Path) -> Settings:
    return parse(json.loads(path.read_text()))
