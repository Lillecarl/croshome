# Bluetooth

Status: working, verified on-device 2026-10-06.

How it was fixed (kept for the record):

- `hci0` (UART, WCN399x) binds; `apbtfw11.tlv` + `apnv11.bin`
  download fine. But it sat `DOWN RAW`, invisible to mgmt, because
  the chip has no valid default BDADDR (`HCI_UNCONFIGURED` until
  userspace assigns one).
- Factory address from persist (`t2m_param/bt_macaddr`);
  `bt-addr.service` (bound to `hci0.device`, 90s poll for QCA setup)
  applies it at boot. Proven zero-touch on a cold boot.
- Plasma needed `bluedevil` (KCM + applet backend) in
  `modules/plasma-mobile.nix`, plus bluedevil in `qmlPackages`
  (the KCM imports `org.kde.bluedevil.components` and
  `org.kde.plasma.private.bluetooth`, both shipped by bluedevil).
