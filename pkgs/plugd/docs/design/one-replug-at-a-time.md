# One replug at a time (croshome#49)

## Problem

fp4 gen 268, boot:

```
13:50:40 plugd.power: port0 is dual, partner True: replugging for 3.0 s
13:51:32 plugd.power: port0 is source, partner False: replugging for 3.0 s
13:51:37 plugd.power: port0 back to sink
13:51:38 plugd.power: port0 back to sink
```

Two replugs wrote `port_type` at the same time. The 52 s between the first
two lines is not the hold: timesyncd stepped the wall clock at 13:51:31
("Initial clock synchronization"), so the lines before it carry the old time.

## Cause

Writers of `port_type` in `plugd_power/__init__.py`:

| caller | holds `_refreshing` |
|---|---|
| `_replug` (timer, `replug_after` s after start) → `_replug_now` | **no** |
| `_refresh` → `_behave` → `_replug_now` (limit or hold released) | yes |
| `_refresh` → `_replug_now` (charger `dropped`) | yes |
| `_refresh` → `_reclaim_sink`, `_leave_power_bank` | yes |
| `start_power_bank`, `stop_power_bank`, `set_port_mode` | yes |
| `stop` | **no**; D-Bus calls still arrive during and after it (the bus stays connected, `supervisor.py` 186-197) |

The timer replug's source step takes the charger offline. A uevent or a
sample refreshes while the timer replug sleeps, sees `dropped`, and starts a
second replug.

With the lock alone, the refresh that waited runs after the replug and
compares against the reading from before it (charger online). If the partner
has not come back yet, it sees `dropped` and replugs once more. Not a loop:
`dropped` fires once per transition, and `replug` refuses a port that is in
its role with a partner. Within one refresh, `_behave` can replug and the
`dropped` branch can replug again.

## Design

1. `_replug` (timer) takes `_refreshing` around `_replug_now`, and skips the
   replug in power bank mode, as the drop branch does. The lock goes in
   `_replug`, not in `_replug_now`: `_replug_now` already runs under it from
   `_refresh`, and an anyio lock is not reentrant.
2. `self._port_written` is set by every write that cycles the contract while
   plugd runs: `_replug_now` when `replug` returned True or raised (a raise
   can come after the source write), `_reclaim_sink` when it reclaimed,
   `_leave_power_bank`, and `set_port_mode` when it wrote.
3. `_refresh` treats a drop as a reason only if no such write ran since the
   reading it compares against:
   - at the top: `dropped = was_online and not online and not self._port_written`,
     then `self._port_written = False`;
   - at the drop site: `if dropped and not self._port_written and ...`, so a
     replug from `_behave` in the same refresh suppresses the drop replug.
4. `stop` sets `self._stopped`, then takes `_refreshing` inside a shielded
   cancel scope. The supervisor cancels `stop` after `STOP_GRACE` (5 s), and a
   replug can hold the lock longer: unshielded, the grace would cancel `stop`
   before it hands charging back. Shielded, the grace delivers no
   cancellation, so stop runs to its end and the supervisor logs no grace
   warning. Under the lock, `refresh` and the power
   bank methods do nothing once `_stopped` is set (`refresh` still returns the
   supplies), so a D-Bus call during or after `stop` writes nothing.

Not one of the existing fields: `_held` is the `charge_behaviour` control,
`_reclaimed` is cleared while the partner is absent (just after a replug), and
a refresh inside `_replug_now` would see the drop and replug.

## Waits

| wait | bound (monotonic) | ends on |
|---|---|---|
| `_refreshing` in `_replug` | one refresh | lock release |
| refreshes and D-Bus calls queued behind a replug | one refresh: power bank leave (≤ 4 holds) + replug (≤ 5 holds) + reclaim (≤ 4 holds); 3 s holds on fp4 | lock release |
| `_refreshing` in `stop` | same | lock release |

`_behave` already holds the lock for a replug today. A D-Bus call can wait
longer than its 25 s default timeout only when one refresh does all three;
that is not new.

## Findings

| # | review | finding | decision |
|---|---|---|---|
| F1 | faults | `stop` writes `port_type` unlocked while D-Bus calls still run | accepted: design 4 |
| F2 | faults | 52 s hold at boot: suspend? | refused by measurement: clock step at NTP sync |
| F3 | faults | one lock hold can be leave + replug + reclaim | accepted: Waits table |
| F4 | faults | timer replug ignores power bank mode | accepted: design 1 |
| F5 | faults | lock in `_replug_now` deadlocks | accepted: design 1 says where |
| F6 | faults | other contract writers and a raising replug do not set the flag | accepted: design 2 |
| F7 | faults | a failed replug is never retried | refused: unchanged today; a retry is a loop risk. A cable pull recovers |
| F8 | faults | PPS writes the contract outside the lock | refused for this change: a refused PPS write is caught and retried next tick |
| S1 | simplicity | lock in `_replug` is right and minimal | kept |
| S2 | simplicity | the second fault costs one replug, not a loop | accepted: Cause reworded |
| S3 | simplicity | no existing field can replace the flag | accepted: noted under Design |
| S4 | simplicity | test 1 and 2 are one test; reuse the source-phase watcher | accepted: Tests |
| S5 | simplicity | fake sysfs text is not bracketed, so `replug`'s guard never fires | accepted: tests reset `port_type` and count source phases |

## Tests (seen failing first)

- Timer replug, then a drop while it holds the source, then a refresh: one
  source phase. Then charger online, refresh, offline, refresh: two.
- Limit release and a drop in the same refresh: one source phase.
- D-Bus `Supplies`, `StartPowerBank`, `SetPortMode` and `StopPowerBank`
  after `stop`: the two that change the port are refused, and nothing writes
  `charge_behaviour` or `port_type`.

## Code review (fresh, after the code)

| finding | decision |
|---|---|
| test 4 raced the 0.2 s timer and used a fixed sleep | fixed: timer at 1 s, the test waits on an event the timer sets |
| the grace warning does not log under the shield | fixed: Design 4 text |
| `set_port_mode` flagged a write of the type the port has | fixed: flag only when the type changes |
| test 3 called `refresh()`, not D-Bus | fixed: D-Bus calls after stop |
- Timer replug with power bank mode on: no source phase from the timer.
