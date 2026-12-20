# Camera

## 2026-10-11: rear blindness was a power rail

The PM8008 camera LDOs had only hardware ranges and the sensor drivers
set no voltage, so each rail kept the PMIC's previous value. L5P (main
rear AVDD) sat at 1.8 V instead of 2.9 V: the sensor answered on CCI
and streamed, but every pixel read black level. This is the "blindness
moved between the rear sensors" below — not aim, not parallax.
Kernel 0008 pins the rails to the vendor values. After it, 15/15
captures (5 rounds x 3 cameras, 30 frames, torch at 64) give real
images on both rears; renders showed a torch-lit surface and braided
cables, main rear in focus.

User-verified the same day: all three cameras work and switch in
Plasma Camera.

Also fixed: WirePlumber listed 13 raw CAMSS nodes as cameras (now
hidden). Stage-0 must pass the generation's DTB or DT patches never
apply (see mobile-nixos `stage-0: choose the DTB before ...`).

Open:
- One `cam` run hung 99 s with zero frames, then segfaulted, and one
  front run gave an all-zero frame — both in the first test right after
  boot, neither reproduced in 15 later runs. Retest after a fresh boot.
- `gcc_camera_axi_clk status stuck at 'on'` WARN on every stream stop
  and at CameraManager start.
- Torch: `/sys/class/leds/{white,yellow}:flash/brightness` 0-255 work;
  the app does not drive them yet.

Status: working, measured in the dark (2026-10-07, phone on its
side in a dim room, headless `cam` captures, analysis in
/tmp/fp4cam/*.bin + analyze.py/ascii.py).

Proven 2026-10-07 (adb shell + local numpy analysis):

- Stream is `3992x2256 ABGR8888` (36,023,808 B/frame, soft ISP
  output, not bayer). Frame0 of every capture is all-0xFF
  (uninitialized buffer); measure from frame1+.
- libcamera exposes only Contrast/Gamma controls: no sensor
  helper for imx582/imx576, so no ExposureTime/AnalogueGain API —
  but the simple-IPA AGC loop still drives the sensor directly
  (gain 0 -> 550 -> 884 across runs, exposure held).
- Sensor subdev ctrls are writable and effective: exposure
  8..2740 lines, analogue_gain 0..978, vertical_blanking up to
  32420 (raises the exposure ceiling; line ~7.2us at 619.2MHz
  pixel rate). AGC converges luma to ~35-36 DN.
- Black-level pedestal is gain-dependent: ~0 DN at min gain,
  ~33-36 DN at max gain. Ship this in imx582.yaml BlackLevel
  when the tuning file is written.
- cam1 (imx582 @1-001a): near-uniform field + one bright blob
  (35..78 DN) — points at darkness with a dim LED-ish source.
- cam2 (imx582 @0-001a): real dim-room scene (22..118 DN,
  light gradient + structure, std 13). Data path, lens and AGC
  all work; the room is just very dark.
- Long exposure verified: vblank=20000 + exposure=15000 drops
  to ~6fps and works; AGC then re-settles (exposure 3014, gain
  978 maxed). Dynamic range visibly improves (33..147 DN).
- Focus: NO lens/VCM/OIS entities in media topology — nothing
  to tune, focus sits at hardware default. Needs VCM driver +
  DT nodes (kernel work) before AF can even be tested.
- Color: means R30/G38/B40 (blue-green cast, uncalibrated CCM
  at max gain). CCM/AWB tuning needs a LIT scene, ideally a
  color target — the dark room cannot calibrate color.

Tuning backlog (upstreamable, needs builds + light):

 Lit-room measurements 2026-10-07 (SSH, settled 12th frames,
analysis in /tmp/fp4cam/lit-*,last-*):

- AGC settled: exposure=2138 lines, gain=0 (floored) on all
  three sensors — plenty of light for the sensor.
- Rear cams: near-uniform luma ~38, rgb balanced (38/40/42),
  std <2.5. Likely facing a close blank surface (table?), not
  the scene — reposition needed for rear tuning.
- Front (imx576, 2872x2156): real structured scene (13..48 DN,
  edges resolved, focus functionally OK) but EXTREME blue cast
  (R17/G24/B122, ~7:1 B:R — no illuminant does that). AWB
  diverges for imx576 with uncalibrated data; backs stay sane.
  Needs CCM/AWB calibration data (lit scene + target).
- FRONT BAYER SWAP (proven 2026-10-07, visually + numerically):
  the orange Grill bag renders blue; swapping R/B channels in
  post renders it natural (orange bag, beige table). Evidence:
  driver reports SRGGB10 for its single mode, programs no flips
  (no 0x0101 anywhere), libcamera finds no flip ctrls so
  bayerOrder() returns native order — yet the stream decodes as
  BGGR. Sensor sends BGGR, labeled RGGB. Fix: report SBGGR10 in
  the imx576 driver (one line, Nura fork first, upstream after
  validation). This also repairs front AWB (stats run on swapped
  channels today). Separate libcamera bug: first-frame debayer
  params are uninitialized garbage
  (gains {1.8e-43, 0, 3.7e19}, zero CCM) — worth filing upstream.
- Rear B (`-c 3`): uniform gray at 3x boost, lens NOT covered
  (user-checked). Its sensor streamed in the dark session, so it
  faces a blank/dark area — reposition both rears at the Grill
  bag (known orange target) for color/focus tuning.
- Rear B is BLIND, not mis-aimed (2026-10-07): rails all come up
  while streaming (vdig/vana1/vana2/vif use=1), frame timing
  tracks exposure, settings identical to the working twin —
  yet 15000-line max-gain frames stay uniform 38.7 DN (std 0.8).
  Zero photons with full power + streaming = optics (smudge?
  internal?) or silicon. Needs a physical lens wipe + recheck;
  only the user can do that part.
- CORRECTION: no dead camera. Blindness MOVED between the two
  rear sensors across sessions (bus@0 saw Huel, then went blind;
  bus@1 was blind, now shows the Grill bag in full orange).
  Same power/streaming, different views = close-range parallax,
  not hardware. Both rear sensors work; aim is everything.
- Rear color verified good: Grill-bag capture renders orange
  with readable print (imx582 path healthy, focus OK at ~1m).
- All /tmp/fp4cam captures now have view-*.jpg renders
  (render-all.py, auto-boost for dark frames).
- PipeWire camera stack verified live 2026-10-07: all 3 cameras
  as `libcamera` devices + 3 Video/Source nodes (WirePlumber
  libcamera monitor + libspa-libcamera, both stock nixpkgs).
  Nothing to wire; concurrent dual capture proven at libcamera
  level, app-side switching is UI work.
- nixpkgs libcamera ships ONLY uncalibrated.yaml for the simple
  IPA (no per-sensor yamls) — a tuned yaml is novel upstream
  work; schema must come from libcamera sources, not guessed.

1. `imx582.yaml`/`imx576.yaml` for the simple IPA (BlackLevel
   from above, CCMs from a lit scene, Agc/Awb rates). Goes
   upstream to libcamera.
2. libcamera sensor helper (C++) for imx582/imx576 gain/exposure
   model — unlocks the standard ExposureTime/AnalogueGain API.
3. Kernel: sensor selection API (crop rects), static
   properties/delays DB entry, VCM + DT for focus.
4. Runtime: nothing to persist — AGC owns exposure/gain; the
   vblank ceiling only matters past ~20ms exposures.

Settled as "pretty solved but not really": capture works end to
end, app is basic, tuning/focus/OIS remain Nura's backlog too.

Proven 2026-10-06 (adb shell): Nura's stack works verbatim here —
no custom bringup was needed. `cam -l` lists all three (`Internal
back camera` x2 + `Internal front camera`) via libcamera 0.7.0's
**simple** pipeline (`qcom-camss` match, soft ISP,
uncalibrated fallback); `cam -c 1 --capture=3` wrote 3 x 36 MB
raw frames. Earlier "zero cameras" was a stale-process trap, not
a driver gap (see below).

Correction to the previous note: libcamera needs no CAMSS-specific
handler for this — the generic simple pipeline claims qcom-camss
(the dedicated camss handler only matters for multi-camera
PipeWire streaming). Kernel side was already Nura-complete:
CAMSS + IMX576/582 modules, full DT wiring, EEPROMs, regulators.

Proven 2026-10-06 (adb shell):

- `plasma-camera` + `koko` installed; app launches after adding
  `kirigami-addons` to the session QML path (was fatal missing
  `org.kde.kirigamiaddons.components`).
- QtMultimedia's pipewire warnings are non-fatal; it goes through
  libcamera 0.7.0, which enumerates both `imx582` sensors (rear
  `1-001a`, second `0-001a`) with only benign crop-rectangle
  warnings (driver lacks selection API; defaults applied).
- BUT `cam -l` → zero cameras: upstream libcamera has no Qualcomm
  CAMSS pipeline handler, so sensors never become cameras. This
  kills every libcamera consumer (plasma-camera, snapshot,
  PipeWire camera portal) regardless of app.
- CAMSS probes with dummy regulators (`vdd-csiphy*-* not found`);
  sensor power rails are not in DT — verify before streaming.

Next: eyes-on test — open Plasma Camera and check the
viewfinder (captured raws read all-0xFF headless: possibly
saturated defaults with no sensor helper, or just what the lens
saw; can't tell without looking). Then: sensor tuning YAMLs,
autofocus/VCM wiring (`lens-focus` still commented in DT),
OIS — all future work, same as Nura's backlog.

Trap: a dead/orphaned camera client holds /dev/media0+video0 and
leaves links ENABLED; the next enumerator gets `Failed to setup
link ... Device or resource busy` and lists zero cameras. `kill`
strays before retesting. `v4l-utils` (media-ctl) now installed
for topology dumps.

Surprise of 2026-10-06 (read-only adb): the CAMSS media
pipeline is fully there — `msm_vfe*` video nodes plus bound
sensors `imx582` (x2 in the entity list) and `imx576`, with
CSID/CSIPHY/RDI entities (`/sys/class/video4linux/*name`).
Kernel has `CONFIG_VIDEO_QCOM_CAMSS=m`, `IMX576=m`,
`IMX582=m`. Upstream marks camera P
(`reference/fairphone-fp4-postmarketos-wiki.md`): focus
locked ~20cm, colours off, brightness adapts, fails in the
dark; no ToF, no actuator, no qdsp piping. So expect a dim
fixed-focus image at best — a working app showing that is
the current ceiling.

App candidates (all in nixpkgs):

- `pkgs.kdePackages.plasma-camera` — native Plasma Mobile app,
  first try since it matches the shell.
- `pkgs.megapixels` (v2.1.0) — postmarketOS app speaking raw
  V4L2; proven on CAMSS-class hardware elsewhere but usually
  needs a per-device config (sensor + post-processing).
- `pkgs.snapshot` (v50.0) — GNOME camera ("computer, tablet,
  or phone" per its description).
- `pkgs.kdePackages.koko` — gallery/viewer only, pairs with
  whichever camera lands.

Open question: which capture stack works with CAMSS here —
PipeWire portal path (plasma-camera/snapshot) or raw V4L2
(megapixels). Don't deliberate, test.

Next: add `plasma-camera` to `systemPackages`, rebuild,
`fastboot boot`, point at anything and see. If it shows no
device, try `megapixels` before debugging drivers.
