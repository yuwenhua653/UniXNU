# Myron WCN7860 on 24A446

This is an experimental native Wi-Fi port for the mainland P11U board.
The supported firmware set is the six Peach files identified in
`wlan_firmware.py` for OS4.0.6.0.XPMCNXM. No modem images or radio
binaries are part of this source tree. The driver checks both GPT copies,
reads the modem slot through the existing UFS queue and verifies all six
digests within that slot before touching the radio. It never combines
files from different slots. The current search covers LUN 0 and LUN 4.
A missing or incompatible set leaves the radio offline.

## Sources and integration

- [Pudding at 7c04be09](https://github.com/daisukiKaffuChino/UniXNU-pudding/tree/7c04be091a1ebf5809296b5d782ce7f0b391f77b/scripts)
  supplies the SM8850 host and the Peach stack derived from
  [WCN7860 rev 0452](https://github.com/u0er/Unixnu-WCN7860-WiFiDriver).
  The build checks individual SHA-256 pins in `wlan-build.json` and stages
  the original license files with the sources.
- `wlan_board.py` checks the public Myron stock Canoe device tree and the
  Myron CNSS overlay. It emits the 199 PHY writes, 13 state machine entries
  and seven clock branches. The driver checks endpoint 17cb:110e and uses
  the P11U board data exclusively.
- [ArmSmmu4K at 4d0d6598](https://github.com/UniXNU/ArmSmmu4K/tree/4d0d6598b1a36aeec3de01091893fa6660e49388)
  supplies the page table builder and stream conflict checks. Myron UFS
  records an external abort accessing the application SMMU global page 1.
  This port forbids reads and writes there. It requires a free nonzero slot
  and an idle, unreferenced context bank 78 or 79. The platform must already
  permit compatible stage-1 translation. The worker verifies control register
  readback, three real translations and two missing mappings with ATOS
  before publishing SID 0x1401 or permitting bus mastering. If unavailable
  the driver stops. No alternate identity mapping is selected.
- The iPhone kernel retains its own IONetworkingFamily. The hardware node
  in the device tree is independent of driver readiness. The two registry
  classes and BSD en0 are only published after firmware readiness. Apple80211
  SET and GET requests use the BSD interface. The 24A446 event patch permits
  the exact 16 plus 540 byte association notification. The management switch
  cancels outstanding work and gates the data path. The worker checks the
  link again for each packet after copying it. The next teardown drains
  queued packets. Frames already submitted cannot be recalled. Physical
  rail shutdown and low-power suspend are unverified.
- Each explicit join needs a new BSS selection and authorization, including
  repeated requests for the same SSID. The worker rechecks cancellation and
  the 30-second deadline after any rescan. An open connection can leave
  without a reset only after confirmed peer removal and queue replacement.
  Protected connections still require a firmware restart. Fault recovery
  and manual switches share a limit of three restarts per boot. If the
  limit is exhausted and a restart is required, the port goes offline with
  EBUSY until reboot. A failed manual restart also leaves the port offline.
- `myron-wlan=0` disables the worker at boot. The worker normally starts
  after the GPU startup sequence, off the storage boot thread. Its firmware
  cache is retained for bounded recovery. Live DMA memory stays pinned until
  reboot even on containment failure. The current path polls rings.

## Validation

The regular source checks exercise the staged UFS reader on synthetic
media, the Apple80211 queue, the command database, SMMU access limits,
ATOS failures, fragmented DMA, startup failures and recovery state.
For offline reproduction, `MYRON_WLAN_SOURCE` can point to the pinned
Pudding checkout and `MYRON_WLAN_DT_CACHE` to a directory containing
`canoe.dtb` and `canoe-peach-cnss.dtsi`. Both inputs retain their hash checks.
The final native build compiles all units with the prepared kernel's own
recipes. A successful build cannot validate physical operation.

The existing local log worker records a numeric `wcn7860` line without
addresses, network names, credentials or packet contents. The phase records
the current preflight or the last completed hardware milestone.

| Phase | Meaning |
| --- | --- |
| 100–103 | Waiting for GPU, reading verified firmware, preparing classes or thread-start failure |
| 110 | Page geometry and MMIO mapping |
| 104 | SMMU preflight. ENOSYS means ATOS verification is unavailable |
| 105–106 | Power resource validation and sequencing |
| 1–3 | Power, clocks and PCIe link |
| 107–109 | DMA allocation, stream reservation and translation verification |
| 4–9 | DMA ready, staged image, SBL, MHI, IPCR and WLFW |
| 10–15 | Mission firmware, copy engines, HTC, WMI and data rings |
| 16 | Initial scan finished. Check err, state and the en0 registry evidence |

The optional `wcnctl` line counts Apple80211 GET and SET calls. The scan
and join counts include rejected requests. The fail and err fields retain
the last failed scan, join, disconnect or power setter type and errno.
The kevfail counter records failed event posts. A zero count does not
prove that user space consumed the events. The worker state numbers are
0 starting, 1 ready, 2 scanning, 3 associating, 4 handshake, 5 online,
6 failed and 7 recovering. State 5 alone does not establish DHCP success.

On the device check Settings, a scan, joining a known WPA2-Personal
network, DHCP and actual traffic with cellular disabled. Check a second
join after toggling Wi-Fi off and on. WPA3-only, enterprise networks,
roaming and low-power behavior have no device validation.
