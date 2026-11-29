# Half-float scanout after Data expansion

Two device observations on 2026-11-29 report `already-expanded`, with the APFS
live container size 17,179,869,184 bytes. The earlier app provisioning pass
reports 15,397 MiB free, 1,646 files and 301 MiB copied, without errors. The
later pass skips the completed migration. This establishes persisted expansion
and application provisioning, independently of the report-file content scanner.

The previous first-frame rejection is absent: all accepted swaps were copied
and retired, with zero counters at all seven NotReady sites and acknowledged
console handoff. Nearly every frame uses the RGhA-to-BGRA CPU conversion.

| Observation | Copies | Average conversion/copy | Maximum |
| --- | ---: | ---: | ---: |
| Earlier | 6434 | 16.751 ms | 148.962 ms |
| Later | 1557 | 16.832 ms | 27.089 ms |

These timings exclude some mapping/cache/fence work and are not measured frame
rates. They alone consume approximately the entire 60 Hz frame budget.

The presenter now retains the donor's exact thresholds and opaque alpha but
uses a 64 KiB lookup table including zeroed negative values. Each aligned pair
of pixels is written with one 64-bit integer store. Odd-width tails and rows
with only 4-byte alignment use 32-bit stores. Source loads tolerate unaligned
addresses. Row bounds use subtraction/division to avoid integer wrap. No
floating-point/vector registers, hardware fences, queue retirement, display
geometry, GPU component, APFS policy or boot-memory ownership changes.

The actual generated converter is compared with the donor implementation for
all 65,536 channel encodings in both transfer modes, aligned and 4-byte-offset
destinations, padded/odd rows, invalid extents and overflowing strides under
ASan/UBSan. CI also compiles an arm64e kernel wrapper with general registers
only and checks for unintended out-of-line pixel loads.

Local host-RAM microbenchmarks at 1200x2608 measured 4.2–4.7 ms/frame for the
donor and 3.3–3.5 ms/frame for the replacement. This is host evidence only,
not a prediction of phone framebuffer bandwidth or UI responsiveness.

The later phone observation also contains 72 pool misses, six overflow
refusals and three client allocation refusals, with a maximum GPU wait of
746,218 microseconds. The port owns only 2 GiB and the logs show memory
reclamation/compression activity. Raising the 128 MiB wired overflow budget
without validating total memory ownership would trade allocation failure for
more VM pressure; this change leaves those limits intact. That remains a
separate source of stalls to investigate after the presentation change.
