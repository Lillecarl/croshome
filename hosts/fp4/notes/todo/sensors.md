# Sensor suite (ALS, gyro, accel, prox, compass)

Status: WORKING via the SSC, not IIO drivers. Compass, light,
accel/tilt and proximity all live on D-Bus 2026-10-07.

How (Nura recipe, verified on-device):

- The IMU/ALS/mag are behind the ADSP Sensor Core; direct
  I2C is prohibited by the hypervisor. Stack: hexagonrpcd
  serves files to the ADSP over fastrpc, libssc talks QMI/QRTR
  (SNS = QRTR service 400), iio-sensor-proxy exposes D-Bus.
- `/rfs` symlinks were missing, so rmtfs served nothing and
  the SNS never started (hexagonrpcd EPIPE on attach).
  `rfs-links.service` recreates them from persist each boot.
- hexagonrpcd needs a serve tree (`-R`): registry files from
  `/persist/sensors/registry` + socinfo absent (defaults).
  `qcom-serve-root.service` builds it each boot. No socinfo
  guesses needed; MTP guesses changed nothing.
- udev: fastrpc nodes GROUP fastrpc MODE 0660 (Alpine uses
  OWNER fastrpc 0600), mount matrix from Nura, plus
  `ssc-accel ssc-proximity` tags — upstream 3.9 only tags
  light+compass for fastrpc-adsp.
- `monitor-sensor`: accel (tilt face-down live), light (lux
  changes live), proximity, compass (live headings).

Proven: fresh ADSP + rfs present + hexagonrpcd attach works
first try, so boot ordering (rfs-links before hexagonrpcd)
suffices with no ADSP kick.

Remaining: screen rotation already works in Plasma;
auto-brightness via new `autobrightness` user unit (lux from
SensorProxy -> backlight with log curve + easing, video-group
write via udev). v1 overrides the manual slider; acceptable.
Proximity screen-off plugs into phone calls later.

Correction 2026-10-06 from `reference/fairphone-fp4-
postmarketos-wiki.md`: postmarketOS marks accel, magnet,
light and proximity all Y on this device. Parts (from the
wiki component table):

- Sixaxis: `LSM6DSOQTR` → driver `IIO_ST_LSM6DSX`,
  explicitly `not set` in our kernel config.
- Magnetometer: `AK09918` → driver `AK09911`, also `not
  set` in our config.
- Light/proximity: `TCS37013H` → mainline driver TBD.

So the bringup is: enable the drivers + DT nodes that Nura
already ships, not new upstream work. DT nodes may also be
absent — compare against the `sm6350-mainline` tree.

Ground truth 2026-10-06 (read-only adb):

- IIO has only PMIC ADCs (`c440000.spmi:pmic@{2,4,6}`) and
  thermal sensors. No accel, gyro, light, proximity or mag.
- I2C names: camera stack (`imx582`, `imx576`, `dw9800w`,
  `lc898219xi`), haptics (`aw8695`), audio (`aw882xx`),
  PMIC (`pm8008`) — no IMU, no ALS/prox chips.
- Kernel config enables none of the usual sensor drivers
  (`BMI`, `LSM6DS`, `IIO_ST`, `TMD`, `STK`, `MPU` families
  all absent/not-set).

User space is the easy part: `pkgs.iio-sensor-proxy`
(packaged) exposes sensors over D-Bus once the kernel shows
them; rotation/auto-brightness consume that bus. No proxy
config will conjure hardware that is not bound.

Per-sensor gates (all shut until drivers + DT nodes land):

1. Accelerometer/gyro (rotation, shake) — usually one IMU
   chip; identify FP4's part first.
2. Ambient light (auto-brightness) + proximity (screen-off
   in calls — matters once `todo/phone.md` gate 1 opens).
3. Compass/magnetometer, barometer if fitted — nice to
   have, after 1–2.

Next: diff our kernel config + DT against Nura's
`postmarketos-qcom-sm6350` / `device-fairphone-fp4` for the
three nodes above, enable, rebuild, re-probe IIO.
