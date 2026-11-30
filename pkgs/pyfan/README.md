# pyfan

Fan control for shitbox. It reads hwmon, sets the nct6798 PWMs, and ramps
slowly, with a model of the CPU cooler's heat capacity.

Status: boilerplate. `pyfan read` prints every hwmon chip as JSON. No code
writes a PWM yet.

Precedent: `sg1-fan` in solid-kubernetes
(`environments/sg1/nixos/pkgs/sg1-fan`, measurements in
`environments/sg1/docs/fans.md`). That service drives a BMC over IPMI. The
control ideas carry over; the hardware access does not.

## Hardware

Read on 2026-11-30, idle desktop, Linux 7.3.4.

| part | what |
|---|---|
| board | ASUS ROG STRIX B550-F GAMING WIFI II |
| CPU | Ryzen 5 5600X, NH-U9S with one NF-A9 PWM |
| GPU 1 | Intel Arc A380 (05:00.0), i915, the host's display |
| GPU 2 | RTX 3060, EVGA (09:00.0), bound to `vfio-pci` for the `win11-4` VM |
| fan chip | nct6798, driver `nct6775` |

### Fan channels

| pwm | RPM at the time | duty | `pwmN_enable` | guess |
|---|---|---|---|---|
| 1 | 992 | 219 (86 %) | 5 | case fan |
| 2 | 1272 | 152 (60 %) | 5 | CPU_FAN, NF-A9 (2000 RPM max) |
| 3 | 991 | 219 (86 %) | 5 | case fan |
| 4 | 0 | 219 | 5 | no tach: 3-pin fan or empty |
| 5 | 0 | 153 | **1** | manual, cause unknown |
| 6 | 0 | 255 | 5 | no tach: 3-pin fan or empty |

`5` is SmartFan IV: the BIOS curve. Every curve follows `pwmN_temp_sel = 8`
except pwm5 (3). The mapping above is a guess until the header-map test runs.

The case fans give only about 990 RPM at 86 %. They are weak fans.

### Temperatures

| source | sensor | value | note |
|---|---|---|---|
| k10temp | Tctl, Tccd1 | 66.5, 59.3 | high for an idle 5600X under an NH-U9S |
| nct6798 | TSI0_TEMP | 67.1 | the CPU again, over SB-TSI |
| nct6798 | SYSTIN | 38 | board, near the case air |
| nct6798 | CPUTIN | 39 | |
| nct6798 | AUXTIN0, AUXTIN3 | 84, 79 | thermistors; VRM or open input, not known |
| nct6798 | AUXTIN1, AUXTIN4 | 59, 38 | not known |
| nct6798 | AUXTIN2 | -63 | not connected |
| i915 | temp1 | 55 | Arc A380; fan1 reads 0 (zero-RPM idle) |
| drivetemp | three disks | 34-43 | |
| mt7921 | temp1 | 44 | Wi-Fi card |

### Power

- CPU: powercap `intel-rapl:0` package energy (AMD RAPL). Root only.
- Arc A380: i915 hwmon `energy1_input`.
- RTX 3060: nothing. See below.

### What the host cannot see

- **The RTX 3060.** It is bound to `vfio-pci`, so no host driver reads it.
  When the VM runs it is the hottest part in the case, and the host sees
  only its effect on the other sensors. Options: read `nvidia-smi` in the
  guest and pass it out (qemu guest agent or virtio-serial), or estimate it
  from the Arc, SYSTIN and the CPU inlet.
- **VRM, chipset, T_Sensor.** No EC readings on this board. See
  *asus-ec-sensors: not possible here*.

## The cooler: Noctua NH-U9S

From Noctua's specification sheet:

| item | value |
|---|---|
| size | 125 × 95 × 68.5 mm without fan |
| weight | 512 g without fan, 618 g with |
| base | copper, nickel plated, 38 × 40 mm |
| heatpipes | 5 × 6 mm copper, soldered to the fins |
| fins | 43, aluminium, nickel plated |

Heat capacity, estimated by part:

| part | basis | mass | J/K |
|---|---|---|---|
| fins | 43 × 95 × 68.5 mm Al, about 0.4 mm thick | ~300 g | ~270 |
| heatpipes | 5 × 6 mm Cu, about 260 mm each | ~85 g | ~33 |
| base | 38 × 40 mm Cu, about 4 mm thick | ~55 g | ~21 |
| rest | steel mounting, solder, wick | ~70 g | ~30 |

**C ≈ 350 J/K**, likely 330–390. All 512 g as aluminium gives 460, the upper
bound. The fins carry most of it, so the fin thickness guess matters little.

The heatpipes keep the fins and the base near one temperature, so one node
models the heatsink. With 0.2–0.35 K/W from the heatsink to the air, the time
constant τ = R·C is about 70 s at a high fan speed and about 120 s at a low
one. The CPU step test replaces these numbers with measured ones.

sg1-fan measured the same shape on a 1U SP5 heatsink of about 460–520 J/K:

- Die to heatsink: Tctl jumps 7–9 °C within 5 s of a load step. Fan speed
  does not change this jump.
- Heatsink to air: the fans set this part. τ went from 16 s at 100 % to
  216 s at 15 %.

A fan change therefore reaches Tctl over minutes. A slow ramp costs almost
nothing in temperature.

## Design

Taken from sg1-fan, with changes for this machine:

- **Zones.** CPU_FAN follows the CPU. The case fans follow the hottest of
  the GPUs, the disks and the CPU's heat.
- **Prediction.** Sustained CPU power (lowest value over the last 30 s)
  selects the duty that holds Tctl at its target at steady state, from the
  measured R per duty. A short burst moves nothing.
- **Slow ramp.** A slew limit on the duty, faster up than down. Down only
  after every sensor has asked for less for a set time, judged a few °C
  hotter than measured. A reading near its limit skips the slew limit.
- **Fail safe.** Different from sg1-fan. A BMC took the fans back by
  itself; the nct6798 keeps the last manual duty when the process dies. The
  service writes `pwmN_enable = 5` back on stop, on crash (`ExecStopPost`)
  and on a watchdog kill. An unreadable required sensor or a stalled fan
  sends every fan to 100 %.
- **State.** A JSON state file with each reading, duty and the reason for
  it, for monitoring.

## Test suite

Each phase logs every sensor once a second to JSONL. A fit script reads the
log. Every phase restores `pwmN_enable = 5` on exit.

1. **Header map.** Move one channel at a time. Record RPM per duty, and the
   start and stop duty of each fan.
2. **Each fan's effect.** One channel at 100 %, the others at their floor,
   then all at 100 %. Which temperatures does each fan move? Does a fan pull
   air away from the GPUs?
3. **CPU step test.** Full load (`stress-ng`) at three CPU_FAN duties. Fit
   `Tss − A·exp(−t/τ)` to get R and C per duty.
4. **GPU heat.** The same on the Arc. The RTX 3060 only with the VM running.

## asus-ec-sensors: not possible here

Checked 2026-11-30, BIOS as shipped on the board.

The B550-E and B550-I entries in `asus-ec-sensors` read VRM, chipset,
motherboard and T_Sensor temperatures from the ASUS EC through `ec_read()`,
under the `\AMW0.ASMX` mutex. This board has the mutex, but no EC:

- No `PNP0C09` device and no `EmbeddedControl` operation region in the DSDT
  or in any of the nine SSDTs.
- No ECDT table. `ec_sys` creates no `/sys/kernel/debug/ec/ec0`.
- `\AMW0.ASMX` only guards the WMI methods `RIOB`/`WIOB` and their siblings,
  which do raw Super I/O port access.
- No `466747A0-70EC-11DE-8A39-0800200C9A66` WMI GUID, so `asus_wmi_sensors`
  does not apply either.
- LibreHardwareMonitor reads the EC on the B550-E and B550-I only. For the
  B550-F it labels the nct6798 voltages, "CPU Core" and "Fan #N", nothing
  more.

A board entry would therefore read nothing. Every board sensor this machine
has is on the nct6798, and the unnamed ones are the AUXTIN inputs. To name
them, watch which one moves in the tests: an AUXTIN that follows CPU load
and not the case air is the VRM or the socket.

LibreHardwareMonitor's ASUS NCT6799D boards (PRIME B650-PLUS) number the fan
headers this way: 0 CHA_FAN1, 1 CPU_FAN, 2 CHA_FAN2, 3 CHA_FAN3, 4 CPU_OPT,
5 AIO_PUMP. In hwmon numbering (+1) that agrees with the guess above: pwm2 is
CPU_FAN, pwm1 and pwm3 are case fans. A different chip and board, so this is
evidence, not proof.
