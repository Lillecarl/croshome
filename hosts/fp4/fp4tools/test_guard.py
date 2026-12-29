from __future__ import annotations

from fp4tools.guard import by_person, counts, touched

# The shape of fp4's /proc/interrupts: per-CPU counts, the chip, its IRQ, the trigger and the name.
BEFORE = """\
           CPU0       CPU1       CPU2       CPU3       CPU4       CPU5       CPU6       CPU7
 11:      51234      40211      30111      20111      10111       9111       8111       7111     GICv3  27 Level     arch_timer
 98:       6366          0          0          0          0          0          0          0  msmgpio  22 Edge      hxcommon
145:         44          0          0          0          0          0          0          0  spmi-gpio   0 Edge      pm8941_pwrkey
146:          6          0          0          0          0          0          0          0  spmi-gpio   1 Edge      pm8941_resin
147:          3          3          0          0          0          0          0          0  spmi-gpio   1 Edge      volume_up
IPI0:       991        882        773        664        555        446        337        228       Rescheduling interrupts
Err:          0
"""


def test_counts_sum_every_cpu_by_name() -> None:
    found = counts(BEFORE)
    assert found["hxcommon"] == 6366
    assert found["volume_up"] == 6
    assert found["arch_timer"] == 176111


def test_lines_without_a_named_irq_are_skipped() -> None:
    found = counts(BEFORE)
    assert "interrupts" not in found
    assert "Err:" not in found


def test_a_rise_in_a_physical_input_is_a_touch() -> None:
    after = counts(BEFORE.replace("6366", "6396"))
    assert touched(counts(BEFORE), after) == ["touchscreen"]


def test_buttons_name_themselves() -> None:
    after = counts(
        BEFORE.replace("     44 ", "     46 ").replace("       6 ", "       8 ")
    )
    assert touched(counts(BEFORE), after) == ["power key", "volume down"]


def test_timers_and_unchanged_counts_are_no_touch() -> None:
    after = counts(BEFORE.replace("51234", "61234"))
    assert touched(counts(BEFORE), after) == []


def test_a_touch_chip_reset_is_no_person() -> None:
    assert by_person(["touchscreen"], chip_reset=True) == []
    assert by_person(["touchscreen"], chip_reset=False) == ["touchscreen"]


def test_a_chip_reset_leaves_the_buttons_counted() -> None:
    assert by_person(["touchscreen", "power key"], chip_reset=True) == ["power key"]
