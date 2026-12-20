# eSIM

Status: eUICC reachable from Linux (2026-10-11). Profile download
untested (needs a carrier activation code).

Proven over adb: nixpkgs lpac lacks the QRTR backend
(`LPAC_WITH_APDU_QMI_QRTR` defaults OFF); rebuilt with it plus
`libqrtr-glib`, `LPAC_APDU=qmi_qrtr LPAC_APDU_QMI_UIM_SLOT=2 lpac chip
info` returns the EID (8903302342…, redacted), SGP.22 2.1.0,
platform `MultiSim_CE_4.2.6_Generic_v1.0`, 428 KB free. Slot 1 (the
physical tray, empty) fails `open logical channel: Internal`.
`lpac profile list` shows one disabled factory test profile
(`MyMNO1`). configuration.nix now ships the rebuilt lpac with those
defaults. Upstream candidate: a `withQmiQrtr` option in nixpkgs lpac.

Remaining: download a real profile, enable it, then check that
ModemManager registers on it (todo/phone.md).

Yes, Linux does eSIM: `pkgs.lpac` (v2.3.0 in nixpkgs, built
with the QMI backend on Linux against libqmi 1.38.0) is an
open-source Local Profile Assistant — it downloads and
manages eSIM profiles given a carrier activation code.

Why this phone specifically has a chance: lpac's QMI-over-
QRTR backend (PR estkme-group/lpac#70) was written by z3ntu —
the same person behind the FP4 Nura port — proven on
Qualcomm smartphones with built-in eSIM on upstream kernel +
postmarketOS. Our modem speaks QRTR (`qrtr0`), same
transport. FP4's eSIM is an ST33 part per the wiki component
table (`reference/fairphone-fp4-postmarketos-wiki.md`).

What does NOT do eSIM here: ModemManager 1.24.2 on-device
exposes no eUICC object for modem 0 — MM is not the LPA in
this stack, lpac is. Don't wait on MM.

Next, in order:

1. Add `lpac` to `systemPackages`, boot, run `lpac driver
   list` / `lpac chip info` — does the ST33 answer over QMI
   UIM (slot select via env var if needed)?
2. If the chip answers: get an eSIM activation code from a
   carrier and `lpac profile download`.
3. If the chip stays silent: QMI UIM channel to the eSIM
   isn't exposed on mainline — falls back to physical SIM
   (or a USB eUICC reader + PCSC backend, which manages only
   that reader's card, not the phone's).
