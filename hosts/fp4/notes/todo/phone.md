# Phone calls / SMS (dialer)

Status: apps confirmed present on-device (Phone, Phonebook,
Spacebar, Angelfish, Settings, Terminal — plus desktop
stowaways like Manage Printing and the NixOS manual).
Packaging question closed; what remains is making calls work.

1. Modem with voice bearer. PROVEN 2026-10-06 over adb:
   `mmcli -L` lists modem 0 `[QUALCOMM INCORPORATED]`, primary
   port `qrtr0 (qmi)`, MPSS firmware
   `MPSS.HI.2.5.1-01069` loaded — the modem-boot/qrtr stack
   works. State is `failed` with reason `sim-missing` (no SIM
   in the phone), which is the expected blocker, not a bug.
   Upstream data point (`reference/fairphone-fp4-
postmarketos-wiki.md`, calls P): placing and receiving
cellular calls already works on Nura — with no audio. SIP
calls (e.g. GNOME Calls as client) work fully including
audio. SMS and mobile data are Y. So gate 1's bearer side is
proven; the missing piece is purely the audio path
(`todo/sound.md`), and `callaudiod` wiring (gate 2) is still
NixOS-specific work.
2. `callaudiod` daemon. DONE 2026-10-11: it is a session-bus
   service (`org.mobian_project.CallAudio`, D-Bus activated), now
   registered by mobile-nixos `plasma-mobile.nix`. Verified: it
   activates and reports AudioMode/SpeakerState/MicState.
3. Audio path: BLOCKED. The FP4 UCM has only a `HiFi` verb, no
   `VoiceCall`, so callaudiod's call mode has nothing to switch to.
   In-call audio needs the modem voice path through the ADSP and
   the mic stack — the same LPASS clock + macro work that
   `todo/sound.md` parks. Until then: SIP calls with a USB-C or
   Bluetooth headset, as on Nura.

eSIM: the eUICC answers over QRTR (`todo/esim.md`); a carrier
profile is the next step for a real bearer.
