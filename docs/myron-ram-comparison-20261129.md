# XNU RAM after the Data expansion

The current phone reports an expanded 16 GiB APFS Data container. This is
persistent storage capacity, not physical RAM assigned to XNU. The generated
myron board still requests only `0x80000000` (2 GiB) of owned memory.

## Current primary-source comparisons

| Port / OS | Configured XNU owned memory | Evidence |
| --- | ---: | --- |
| myron / iOS 27 | 2 GiB | Generated `board.toml`, `payload_adt.py`, firmware memory contract |
| sheng / default iPadOS 27 | 4.75 GiB (`0x130000000`) | [Pinned board.toml](https://github.com/UniXNU/UniXNU-sheng/blob/993f6bdd2c0eb01181f69a25a302eb6eed1e4059/board.toml) |
| pipa | 5.75 GiB (`0x170000000`) | [Pinned board.toml](https://github.com/xVanTuring/UniXNU-pipa/blob/cdb3d62771e31d48d832853ee0c90964346d78da/board.toml) and [README](https://github.com/xVanTuring/UniXNU-pipa/blob/cdb3d62771e31d48d832853ee0c90964346d78da/README.md) |

These are source configurations, not an independent test of those devices.
The pipa README's older geometry table still says 4 GiB, but its later memory
section and current board configuration agree on 5.75 GiB. The sheng 6 GiB
setting is a macOS override using excluded/outside ranges, not its default
iPadOS allocation. Its top-level `dram_size` is not the owned-memory request.
The xiaomi17u repository inspected here does not expose a comparable board
allocation, so no RAM amount is inferred from its SoC or physical RAM SKU.

## What the current device evidence supports

The later 2026-11-29 observation has 72 GPU pool misses, six overflow refusals
and three client allocation refusals. It also contains VM compression and
`killing_idle_process` records. Idle-exit records alone are not proof of OOM,
and the GPU's own limits can refuse allocations while system pages remain.
Together with the 2 GiB ownership limit, these justify prioritizing more XNU
RAM; they do not establish that RAM is the only cause of slow rendering.

The GPU pool is separately capped at 256 MiB plus 128 MiB reclaimable overflow.
Increasing this wired budget within the present 2 GiB could worsen VM pressure.
The presentation path also spends about 16.8 ms per frame converting/copying
half-float pixels, and production boot arguments still require `cpus=1`.
The CPU argument is a source-policy finding, not a new measured CPU topology.

## Why changing only owned_memory_size is invalid

The reviewed firmware publishes `[0x8c0000000, 0x942000000)`, totaling 2080 MiB.
The following coupled values must agree for an increased allocation:

- `MemoryWindow.h`: published base/length, also used by the SEC MMU map.
- `BootMemory.c`: validates original bootloader FDT RAM and reservations,
  GOP, EFI and GCD ownership before publishing memory; its allocation probe
  is currently fixed at 2 GiB (`0x80000` EFI pages).
- Generated `dts/myron.dts`, `payload_adt.py` and `board.toml`: physical window
  and loader-owned size.
- `firmware_memory_contract.py`: exact reviewed source hashes, enforced during
  firmware construction and promotion; loader/boot tests assert this geometry.

The generated DTS describes our deliberately restricted window. It is not
evidence that the phone has no other RAM, nor proof of the physical region
immediately above it. The available recent iOS logs do not contain a complete
original bootloader FDT / reservation map.

## Expansion decision

Use **4 GiB as the first qualification target**, conditional on this phone's
actual safe RAM ranges. With the current base and 32 MiB overhead, that would
require a validated window ending at `0x9c2000000`; this is a candidate extent,
not an approved physical range. Validate RAM coverage, every reserved interval,
GOP/EFI/GCD ownership and the SEC mapping before changing the production values.
Then qualify allocation/loader handoff and the XNU/GPU physical-address path,
including arithmetic at and across 4 GiB, before issuing a phone test package.

[ShengBootMemoryDxe](https://github.com/UniXNU/uefi-sheng/blob/b303410c8e401fc9419ae65a024356ed09a438ef/Platforms/Xiaomi/shengPkg/Drivers/ShengBootMemoryDxe/ShengBootMemoryDxe.c)
illustrates intersecting firmware RAM with GCD holes and subtracting reservations.
Its particular limits and addresses are board-specific and must not be copied.
Multi-range adoption is an alternative if no adequate contiguous window exists;
its loader and XNU requirements need separate verification for this iPhone kernel.

No production RAM size, GPU budget, CPU count or Data layout is changed by this
review. A larger RAM configuration has not yet passed firmware or phone testing.

## Existing display-check failure

Run 46210607071 stopped before the full build: the lifecycle test extracted
format predicates up to an obsolete half-float table comment. The new table
changed that comment, causing `ValueError: substring not found`. Extract the
three actual predicates by their signatures instead. The lifecycle decisions
and negative controls remain unchanged; this is a test-harness repair, not a
RAM or phone performance fix.
