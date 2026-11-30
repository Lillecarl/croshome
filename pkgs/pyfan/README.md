# pyfan

Fan control for shitbox. It reads hwmon, sets the nct6798 PWMs, and ramps
slowly, with a model of the CPU cooler's heat capacity.

Status: the control loop is built and tested in a dry run on shitbox; it
has not driven the fans yet. `services.pyfan` (modules/nixos/pyfan.nix) runs
it, with shitbox's settings in `hosts/shitbox/fans.nix`, still disabled.

```sh
pyfan read --gpu 0000:09:00.0          # every sensor, as JSON
pyfan run --dry-run CONFIG              # decide every round, write nothing
pyfan --verbose run CONFIG              # control the fans (root)
pyfan release CONFIG                    # hand the channels back to the BIOS
```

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
| BIOS | 3621, 2025-01-13. ASUS's latest is 3645, 2026-09-14, "Improve system compatibility" |

Documents, outside the repository:
`~/Documents/hardware/rog-strix-b550-f-gaming-wifi-ii/`.

- `E18592_…_manual.pdf`: the user's manual, E18592, first edition, August
  2021, from a mirror (doc.moyo.ua). ASUS lists the same edition. `manual.txt`
  is its text. `layout-15.png` is the board layout page.
- `E17678_…_B550-XE_…_BIOS_EM_WEB.pdf`: the BIOS manual of the STRIX
  B550-XE, a sibling. ASUS publishes no BIOS manual for this board. The
  B550-XE has an EC, so its VRM and chipset readings do not apply here.

### Fan headers

From the manual (pages 1-2 and 1-9). Each is 4-pin, 1 A, 12 W.

| header | place on the board | default | note |
|---|---|---|---|
| CPU_FAN | top edge, right of the socket | Q-Fan | shares one control with CPU_OPT |
| CPU_OPT | top edge, beside CPU_FAN | Q-Fan | shares one control with CPU_FAN |
| CHA_FAN1 | below the socket, by the VRM, above PCIEX16_1 | Q-Fan | |
| AIO_PUMP | beside CHA_FAN1 | full speed | |
| CHA_FAN2 | bottom edge, right | Q-Fan | below the GPUs |
| CHA_FAN3 | bottom edge, middle | Q-Fan | below the GPUs |

The manual also says to connect chassis fans when using several graphics
cards.

### Fan channels

| pwm | header (inferred) | RPM | duty | `pwmN_enable` |
|---|---|---|---|---|
| 1 | CHA_FAN1 | 992 / 828 | 219 / 191 | 5 |
| 2 | CPU_FAN, NF-A9 (2000 RPM max) | 1272 / 895 | 152 / 121 | 5 |
| 3 | CHA_FAN2 | 991 / 834 | 219 / 191 | 5 |
| 4 | CHA_FAN3, nothing connected or 3-pin | 0 | 219 / 191 | 5 |
| 5 | CPU_OPT, nothing connected | 0 | 153, fixed | **1** |
| 6 | AIO_PUMP, nothing connected or 3-pin | 0 | 255 | 5 |

Two readings, 21:14 and 21:28. The mapping is the ASUS order that
LibreHardwareMonitor uses for its NCT6799D boards. Three facts here agree
with it:

- pwm6 holds 255: the manual's "AIO_PUMP: full speed".
- pwm5 sits in manual mode at a fixed duty and is the only channel that does
  not follow the CPU. CPU_OPT shares CPU_FAN's control in the BIOS, so the
  chip's own channel for it is not used.
- pwm1, pwm3 and pwm4 always hold the same duty: three chassis headers on one
  BIOS curve.

The header-map test proves it.

`5` is SmartFan IV: the BIOS curve in the chip. Every curve follows
`pwmN_temp_sel = 8`, which is SMBUSMASTER 0 in the nct6798 source table:
the CPU temperature over SB-TSI (`TSI0_TEMP`). pwm5 points at 3 (AUXTIN0),
but it is in manual mode, so that has no effect.

The BIOS curves follow every jitter of the CPU temperature. Sampled every
5 s at idle: pwm2 went 96 → 87 → 90 → 101 → 87, and the chassis fans moved
with it. This is what a slow controller removes.

The case fans give about 830 RPM at 75 % and 990 RPM at 86 %. They are weak
fans.

### Temperatures

| source | sensor | value | note |
|---|---|---|---|
| k10temp | Tctl, Tccd1 | 43–48 idle, 66.5 under light load | |
| nct6798 | TSI0_TEMP | follows Tctl within 1 °C | the CPU over SB-TSI; the BIOS curves' source |
| nct6798 | SYSTIN | 38–39 | board ("MotherBoard" in the BIOS) |
| nct6798 | CPUTIN | 34–39 | |
| nct6798 | AUXTIN0, AUXTIN3 | 83, 79, flat | **floating inputs, not sensors** |
| nct6798 | AUXTIN1 | 59–60 | not known |
| nct6798 | AUXTIN4 | 38–39 | not known; tracks SYSTIN |
| nct6798 | AUXTIN2 | -63 | open thermistor input; perhaps the empty T_SENSOR header |

AUXTIN0 and AUXTIN3 held 83 and 79 °C, to the degree, for a minute while
Tctl moved 43–48 °C. Another owner of this board reported the same pair
(96 and 84 °C) on the ROG forum. An ASUS moderator answered that they are
"uncalibrated … erroneous/unconnected". A second owner reported that HWiNFO
shows no VRM temperature on this board.

The board has a T_SENSOR header (bottom edge). A 2-pin 10 kΩ thermistor
probe there gives one more real temperature. Placed in the GPU exhaust, it
would be the best stand-in for the RTX 3060 that the host cannot read. Which
AUXTIN reads it is not known; AUXTIN2 is the likely one.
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
- **VRM, chipset.** No EC readings on this board. See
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

- **Fans, not zones.** The chassis has no airflow zones: every fan moves
  the same air. A fan is one or more channels at one duty (CHA_FAN1-3
  together), and it lists every sensor it answers to. The CPU fan answers to
  the CPU; the case fans to the RTX, the Arc, the disks, the board and the
  CPU's heat. The highest demand wins.
- **Prediction.** Sustained power (lowest value over the last 30 s)
  selects the duty whose steady state `inlet + R(duty)·P` stays at the
  target. Power can be a sum of sources. A short burst moves nothing. The
  CPU's power is AMD's RAPL energy MSR, which the `intel_rapl_msr` driver
  exposes as powercap `package-0` (root only).
- **Thermal mass.** `τ = R(duty)·C`, with C the NH-U9S's 350 J/K. From τ,
  the present temperature and the steady state, the model gives the seconds
  until the target. Less than the fan's `horizon` skips the slow ramp.
- **Slow ramp.** Up at `up_rate` %/s (1 for the CPU, 0.5 for the case).
  Down only after every sensor has asked for less for `down_delay`
  (60 s, 120 s), judged 3 °C hotter than measured, then at `down_rate`
  (0.25, 0.2 %/s). A reading past its curve's last point jumps.
- **Start.** From the duty the BIOS curve had, so taking over moves
  nothing at once.
- **Fail safe.** Different from sg1-fan. A BMC took the fans back by
  itself; the nct6798 keeps the last manual duty when the process dies.
  Before taking a channel the service saves its `pwmN_enable` and value to
  `/run/pyfan/saved.json`, and restores them on stop, from `ExecStopPost`
  after a crash or watchdog kill, and at the next start if a saved file is
  left. An unreadable required sensor, a reading at `crit` or a fan under
  its tach floor sends every fan to 100 %. The RTX is optional: unreadable
  while the VM owns it, it asks the case fans for 60 %.
- **State.** A JSON state file with each reading, duty and the reason for
  it, for monitoring.

## First live run

2026-11-30, 15 minutes in the foreground as root, settings as in
`hosts/shitbox/fans.nix` before the tuning below. Log:
`live-1.log` in that session's scratchpad, not kept.

- Take-over at the BIOS duties (CPU 38 %, case 67 %): nothing moved at once.
- `stress-ng --cpu 12` for 240 s, 52-62 W package: CPU_FAN climbed
  43 → 69 % smoothly, up to 1400 RPM. Tctl settled at 74.5 °C. The case
  fans held about 50 %, set by the CPU's heat. No alarm.
- The power prediction never engaged: the guessed `r_total` was too low.
  Measured at 69 %: (74.5 − 40) / 53 W ≈ 0.65 K/W. `fans.nix` now carries
  that point.
- After the load: CPU_FAN held 60 s, then fell at 0.25 %/s; the case fans
  waited 120 s, then went 64 → 43 % at 0.2 %/s. They stop at 43, not the
  35 % floor: SYSTIN 39 °C judged 3 °C hotter asks for 41 %.
- Flaw: Tctl bursts of 20-30 s from background work moved CPU_FAN
  36 → 45 % and back, on the global 10 s smoothing. The die-to-heatsink
  jump that makes them is the same at every fan speed. Tctl now has its own
  60 s smoothing, about the heatsink's τ; `crit` still sees the raw value.
- Release at the end: all four channels back to `pwmN_enable = 5`,
  `saved.json` removed.

## GPU load tests

2026-11-30, pyfan running as the service, 4 minutes of load and 3 of
cool-down each, sampled every 10 s.

| | Arc A380, vkmark headless | RTX 3060, gpu-burn (CUDA) |
|---|---|---|
| power | 40-50 W (limit 75) | 170 W (its limit), 100 % util |
| temperature | 59-61 °C, flat | 61 → 73 °C in 2 minutes, then flat |
| card's own fan | | 55 → 78 % |
| clocks | | 1730-1830 MHz, no throttling, no compute errors |
| case fans | did not react | 51 → 72 % in 2.5 minutes (`rtx` curve) |
| after the load | | 46 °C within 30 s, card fans stop; case held 120 s |

- vkmark is a light load for the Arc; a heavier Vulkan load is still to
  run. The Arc's cooler handles it alone.
- SYSTIN fell 39 → 37 °C when the case fans sped up: it sees the case air,
  not only the board.
- The disks held the case fans near 50 % at 45-47 °C for nothing. They are
  SATA SSDs rated 0-70 °C; their curve now starts at 55 °C.
- gpu-burn built against CUDA 13.5 ran on the 595.112.07 driver (CUDA
  13.2): minor-version compatibility. It needs a nixpkgs with
  `cudaSupport = true`, or it is marked unavailable.

## The GPUs' own fans

Both GPUs drive their own fans; pyfan only reads them.

- RTX 3060: the NVIDIA driver's curve. 0 RPM at idle below about 50 °C,
  78 % at 73 °C under 170 W. NVML could take it over
  (`nvmlDeviceSetFanSpeed_v2`); not done, because the card's firmware sees
  the hotspot and memory junction temperatures, which NVML does not report
  on GeForce.
- Arc A380 (ASRock, subsystem `1849:6004`): the card's firmware. Linux
  exposes `fan1_input` only, no PWM. Under vkmark (31-51 W) the fan ran
  870-1160 RPM at 57-64 °C; it stopped within 5 s of the load ending, at
  53 °C. So it has a firmware zero-RPM mode, starting near 57-60 °C.

### Arc idle power and ASPM

The Arc idles at about 20 W (`energy1_input`), high for an A380. Intel's
guidance for Arc idle power is PCIe ASPM L1, enabled in the BIOS. Here
ASPM is off on every link (`l1_aspm = 0`), though every port on the
Arc's path advertises L1.

Under the `default` policy the kernel enables only what the BIOS enabled
(`link->aspm_default`, drivers/pci/pcie/aspm.c); a sysfs `l1_aspm` write
only clears a state from the disable list, so it changes nothing. Tested
2026-11-30 with every other link marked disabled and the policy set to
`powersave`: L1 came on for the GPU (05:00.0) and its audio (06:00.0), but
not for the card's upstream link to the chipset (03:00.0), and the idle
power stayed at 20 W. Reverted. Next: the BIOS ASPM options at a reboot.
Two monitors, one at 165 Hz, may keep the Arc's memory clock up anyway.

## Idle floors

2026-11-30. `pyfan sweep`, 10 s per point, idle machine:

| | max | lowest steady | stalls | restarts at |
|---|---|---|---|---|
| CPU_FAN (NF-A9) | 1942 RPM | 403 RPM at 20 % | 15 % (269 RPM), stopped at 10 % | 12.5 % |
| CHA_FAN1/2 | 1100 RPM | 413-445 RPM at 35 % | below 20 % | 27.5 % (CHA2), 32.5 % (CHA1) |

The case fans' tach reads garbage near their stall (6994 RPM at 25 %).

With the CPU fan stopped during the sweep, Tctl rose 45 → 68 °C in about a
minute at idle: the CPU fan never stops. Its floor is 20 % now.

`pyfan hold`, case fans at 0 % for 10 minutes, CPU fan under pyfan, idle:
SYSTIN 40 → 41 °C, RTX 44 → 47 °C (its fans stayed off), Arc 55-56 °C flat,
AUXTIN1 60 → 62 °C, Tctl unchanged. Everything rose 1-3 °C and levelled.

So the case fans stop at idle (`idle_stop`): at their 35 % floor with no
sensor asking for more, judged 3 °C hotter, for 120 s, they stop; a sensor
asking for more than the floor kicks them to 40 %, above the restart duty.
The board curve starts at 45 °C so SYSTIN at 41 does not cycle them.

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
