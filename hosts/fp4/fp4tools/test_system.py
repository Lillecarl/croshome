from __future__ import annotations

from .system import Switch, switch_of


def test_running_switch() -> None:
    shown = "ActiveState=activating\nResult=success\nExecMainStatus=0\n"
    assert switch_of(shown) == Switch("activating", "success", "0")
    assert Switch("activating", "success", "0").running


def test_finished_switch() -> None:
    shown = "ActiveState=active\nResult=success\nExecMainStatus=0\n"
    ended = switch_of(shown)
    assert ended is not None
    assert ended.succeeded
    assert not ended.running


def test_failed_switch() -> None:
    shown = "ActiveState=failed\nResult=exit-code\nExecMainStatus=4\n"
    ended = switch_of(shown)
    assert ended is not None
    assert not ended.succeeded
    assert not ended.running


def test_unit_that_never_ran_is_no_success() -> None:
    ended = switch_of("ActiveState=inactive\nResult=success\nExecMainStatus=0\n")
    assert ended is not None
    assert not ended.succeeded


def test_no_output_has_no_result() -> None:
    assert switch_of("") is None
