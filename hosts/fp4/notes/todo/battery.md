# Battery level detection

Status: fixed in userspace. The kernel was fine all along:
`pm7250b-charger`, `qcom_qg` (capacity, voltage, temp all valid) and
the tcpm supply all bind from the board DT (`pm7250b_charger`,
`pm7250b_qgauge`, `pm7250b_typec` stanzas). The `bat-therm -19` at
boot is probe-order noise; the sensor resolves (qg reports temp).

The actual gap was `services.upower.enable` missing from
`modules/plasma-mobile.nix`: PowerDevil had no D-Bus source, so
Plasma showed nothing. Enabled; `upower -d` now reports
`qcom_qg ... fully-charged 100%`.

To verify on-screen: check the Plasma battery indicator.
