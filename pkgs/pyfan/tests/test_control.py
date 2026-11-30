from __future__ import annotations

import math

import pytest
from pyfan import config, control, thermal

CURVE = [[40, 30], [70, 60], [85, 100]]


def _fan(**kw: object) -> config.Fan:
    d: dict[str, object] = {
        "name": "case",
        "pwms": [1, 3],
        "sensors": [{"name": "t", "source": "hwmon:x/t", "curve": CURVE}],
        "floor": 30,
        "up_rate": 1.0,
        "down_rate": 0.2,
        "down_delay": 60,
        "down_margin": 3,
        "deadband": 2,
    }
    d.update(kw)
    return config.parse({"fans": [d]}).fans[0]


def test_climbs_at_up_rate() -> None:
    fan = _fan()
    t = control.fan_targets(fan, {"hwmon:x/t": 70.0}, {}, 30.0, 100.0)
    assert (t.up, t.urgent) == (60.0, False)
    s = control.step_fan(control.FanState(30.0), t, now=0, dt=2.0, fan=fan)
    assert s.duty == 32.0


def test_past_last_curve_point_jumps() -> None:
    fan = _fan()
    t = control.fan_targets(fan, {"hwmon:x/t": 90.0}, {}, 30.0, 100.0)
    assert t.urgent
    assert control.step_fan(control.FanState(30.0), t, 0, 2.0, fan).duty == 100.0


def test_falls_only_after_delay_then_slowly() -> None:
    fan = _fan()
    t = control.fan_targets(fan, {"hwmon:x/t": 40.0}, {}, 60.0, 100.0)
    assert t.down == 33.0  # judged 3 °C hotter
    s = control.FanState(60.0)
    s = control.step_fan(s, t, now=0, dt=2, fan=fan)
    assert (s.duty, s.low_since) == (60.0, 0)
    s = control.step_fan(s, t, now=59, dt=2, fan=fan)
    assert s.duty == 60.0
    s = control.step_fan(s, t, now=60, dt=2, fan=fan)
    assert s.duty == pytest.approx(59.6)


def test_a_demand_inside_the_deadband_resets_the_wait() -> None:
    fan = _fan()
    s = control.FanState(60.0, low_since=0)
    t = control.Targets(up=59.0, down=59.0, urgent=False, why="")
    assert control.step_fan(s, t, now=100, dt=2, fan=fan) == control.FanState(60.0)


def test_optional_sensor_missing_asks_for_its_missing_duty() -> None:
    fan = _fan(
        sensors=[
            {"name": "t", "source": "hwmon:x/t", "curve": CURVE},
            {
                "name": "rtx",
                "source": "gpu:0000:09:00.0",
                "curve": CURVE,
                "required": False,
                "missing": 55,
            },
        ]
    )
    t = control.fan_targets(fan, {"hwmon:x/t": 40.0}, {}, 30.0, 100.0)
    assert (t.up, t.why) == (55.0, "rtx unreadable")


def test_required_sensor_missing_fails_safe() -> None:
    t = control.fan_targets(_fan(), {}, {}, 30.0, 100.0)
    assert (t.up, t.urgent) == (100.0, True)


PREDICT = {
    "power": ["rapl:package-0", "gpu-power:0000:09:00.0"],
    "inlet": "hwmon:x/inlet",
    "target": 80,
    "capacity": 350,
    "r_total": [[20, 0.8], [100, 0.4]],
}


def test_prediction_sums_power_and_finds_the_lowest_duty() -> None:
    fan = _fan(
        sensors=[
            {"name": "cpu", "source": "hwmon:x/t", "curve": CURVE, "predict": PREDICT}
        ]
    )
    temps = {"hwmon:x/t": 50.0, "hwmon:x/inlet": 30.0}
    power = {"rapl:package-0": 60.0, "gpu-power:0000:09:00.0": 40.0}
    t = control.fan_targets(fan, temps, power, 30.0, 100.0)
    # 30 + r·100 ≤ 80 → r ≤ 0.5 → duty ≥ 80
    assert t.up == 80.0


def test_prediction_is_urgent_when_the_target_is_near() -> None:
    p = (
        config.parse(
            {
                "fans": [
                    {
                        "name": "c",
                        "pwms": [2],
                        "sensors": [
                            {
                                "name": "s",
                                "source": "a",
                                "curve": CURVE,
                                "predict": PREDICT,
                            }
                        ],
                    }
                ]
            }
        )
        .fans[0]
        .sensors[0]
        .predict
    )
    assert p is not None
    # at 20 % duty: Tss = 30 + 0.8·100 = 110, τ = 280 s
    tss = thermal.steady_state(p, 20, 100, 30)
    assert tss == pytest.approx(110)
    assert thermal.time_to(80, 79, tss, thermal.time_constant(p, 20)) < 30
    assert math.isinf(thermal.time_to(80, 50, 70, 280))


def test_alarm_on_crit_and_on_a_stalled_fan() -> None:
    fan = _fan(
        sensors=[{"name": "t", "source": "hwmon:x/t", "curve": CURVE, "crit": 95}],
        tach={"1": 300},
    )
    s = config.Settings(fans=(fan,))
    running = {"case": control.FanState(40.0)}
    assert (
        control.alarm(s, {"hwmon:x/t": 96.0}, {1: 900}, running, 0)
        == "t at 96.0°C, crit 95.0"
    )
    assert (
        control.alarm(s, {"hwmon:x/t": 50.0}, {1: 0}, running, 0)
        == "fan on pwm1 reads 0 RPM, under 300"
    )
    assert control.alarm(s, {"hwmon:x/t": 50.0}, {1: 900}, running, 0) is None
    assert control.duties(s, running, "x") == {1: 100.0, 3: 100.0}


def test_tach_ignored_while_stopped_and_while_spinning_up() -> None:
    fan = _fan(tach={"1": 300}, idle_stop=True, start=40)
    s = config.Settings(fans=(fan,))
    cool = {"hwmon:x/t": 50.0}
    assert control.alarm(s, cool, {1: 0}, {"case": control.FanState(0.0)}, 100) is None
    kicked = {"case": control.FanState(40.0, running_since=100)}
    assert control.alarm(s, cool, {1: 0}, kicked, 105) is None
    assert control.alarm(s, cool, {1: 0}, kicked, 111) is not None


def test_idle_stop_waits_at_the_floor_then_stops_and_kicks_back() -> None:
    fan = _fan(idle_stop=True, start=40, floor=30, down_delay=60)
    cold = control.fan_targets(fan, {"hwmon:x/t": 30.0}, {}, 31.0, 100.0)
    assert (cold.up, cold.down) == (30.0, 30.0)
    s = control.FanState(31.0)  # inside the deadband above the floor
    s = control.step_fan(s, cold, now=0, dt=2, fan=fan)
    assert (s.duty, s.floor_since) == (31.0, 0)
    s = control.step_fan(s, cold, now=59, dt=2, fan=fan)
    assert s.duty == 31.0
    s = control.step_fan(s, cold, now=60, dt=2, fan=fan)
    assert s == control.FanState(0.0)
    # At the floor's own demand a stopped fan stays stopped.
    assert control.step_fan(s, cold, now=200, dt=2, fan=fan) == s
    warm = control.fan_targets(fan, {"hwmon:x/t": 45.0}, {}, 0.0, 100.0)
    assert warm.up == 35.0
    s = control.step_fan(s, warm, now=300, dt=2, fan=fan)
    assert s == control.FanState(40.0, running_since=300)


def test_a_warmer_sensor_resets_the_stop_wait() -> None:
    fan = _fan(idle_stop=True, start=40, floor=30, down_delay=60)
    s = control.FanState(30.0, floor_since=0)
    t = control.Targets(up=30.0, down=33.0, urgent=False, why="")  # judged warmer
    assert control.step_fan(s, t, now=59, dt=2, fan=fan).floor_since is None


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"curve": [[50, 30], [40, 60]]}, "strictly increasing"),
        ({"tach": {"9": 300}}, "tach for channels"),
    ],
)
def test_config_rejects(change: dict[str, object], message: str) -> None:
    sensor: dict[str, object] = {"name": "t", "source": "s", "curve": CURVE}
    fan: dict[str, object] = {"name": "f", "pwms": [1], "sensors": [sensor]}
    if "curve" in change:
        sensor["curve"] = change["curve"]
    else:
        fan.update(change)
    with pytest.raises(config.ConfigError, match=message):
        config.parse({"fans": [fan]})


def test_config_rejects_a_channel_in_two_fans() -> None:
    f = {"pwms": [1], "sensors": [{"name": "t", "source": "s", "curve": CURVE}]}
    with pytest.raises(config.ConfigError, match="two fans"):
        config.parse({"fans": [f | {"name": "a"}, f | {"name": "b"}]})


def test_own_smoothing_drives_the_curve_and_crit_sees_raw() -> None:
    fan = _fan(
        sensors=[
            {
                "name": "tctl",
                "source": "hwmon:x/t",
                "curve": CURVE,
                "crit": 95,
                "smoothing": 60,
            }
        ]
    )
    s = fan.sensors[0]
    assert s.key == config.smoothed_key("hwmon:x/t", 60) == "hwmon:x/t~60"
    burst = {"hwmon:x/t": 84.0, s.key: 50.0}
    t = control.fan_targets(fan, burst, {}, 30.0, 100.0)
    assert (t.up, t.urgent) == (40.0, False)
    settings = config.Settings(fans=(fan,))
    states = {"case": control.FanState(40.0)}
    assert control.alarm(settings, {"hwmon:x/t": 96.0}, {}, states, 0) is not None
