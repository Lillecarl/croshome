# NFC

Status: works (2026-10-11). `nfctool -d nfc0 -1` powers the
controller; `nfctool -d nfc0 -p Initiator` finds an ID card. Six polls
found it, three of them after a power off/on (`-0`/`-1`).

Chip: ST21NFCD on `i2c0` (bus 3) at 0x08. IRQ is TLMM 9 and reset is
TLMM 6 (active low). It speaks raw NCI 2.0 (manufacturer 0x02), with no
NDLC framing. A raw read at 0x08 returns `60 00 1f ...`
(CORE_RESET_NTF). Stock st-nci always adds NDLC framing, so it cannot
talk to this chip.

Driver: kernel 0010-0014 come from sm6350-mainline/linux PR #14
(Kristian Brox's v4 `st,st21nfcd` series plus FP4 fixes). The PR is
open; drop the patches when the fork merges it. The PR uses
`LN_BB_CLK3`. Downstream (`lagoon-mtp.dtsi`) names `LN_BB_CLK2` with
`st,clk_pinctrl`, and its driver never enables that clock.

Open:
- The fork maintainer reports a wedge (`nci_start_poll: failed to set
  local general bytes`) when polling starts, stops with no tag
  present, and starts again (gnfc). Not reproduced here: five no-tag
  start/stop rounds and a power cycle, then the card was found again
  (2026-10-11). nfctool stops a poll by closing its netlink socket,
  not with NFC_CMD_STOP_POLL as gnfc does, so that path is untested.
- No userspace beyond nfctool. neard is installed but its daemon is
  not enabled, and nothing reads NDEF yet.
- Card emulation and the secure element are untested.
