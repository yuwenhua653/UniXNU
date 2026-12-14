# Myron iOS 27.0.1 on 24A446

## What the phone showed

On package #233 the two-core entry booted. PosterBoard queried the version,
Extensions and GalleryCache directories on writable APFS with content protection
off. The native value was 0 and the effective value was 4. The version 60 and
61 SQLite files and their WAL and SHM files existed. Both directory trees
still had empty Extensions and GalleryCache. The scene initializer trapped
with a missing data store at the same PosterBoard image offset 0x266858.
A zero main-file user_version alone cannot resolve what migration committed.

The display accepted 1,247 frames with zero rejections. All 1,854 submissions
retired. The icon service reported Vulkan -5. No captured timestamp ties this
error to entering App Library. Pairs of contiguous allocation scan messages
repeat during the session. The allocation log does not name the process.

## Reference checks

* [Xiaomi 17 phone catalogs](https://github.com/daisukiKaffuChino/UniXNU-pudding/blob/6571dfc1220614027e09e4a82239955628343cc5/scripts/pudding_var_overlay_mount.c#L1348-L1431)
  address missing phone manifests under the iPadOS 17 profile. Inspect both
  phone and generic indexes on the real iPhone OS image before considering
  a replacement. Keep the iPhone12,1 donor, 7565 selection and both layers.
* [Asteroids on iPhone 24A446](https://github.com/filipnavara/UniXNU-asteroids/blob/1913e0d160380435f443f5b37a0df9500eee35c6/README.md#L29-L31)
  reports delayed working wallpaper. Its [Data volume policy](https://github.com/filipnavara/UniXNU-asteroids/blob/1913e0d160380435f443f5b37a0df9500eee35c6/package/BootWatchdogPolicy.c#L59-L66)
  identifies inconsistent file protection metadata as a store viability issue.
  Myron scopes compatibility to PosterBoard on this volume. The opt-in only
  interprets a successful class-zero reply. There is no xattr write, access
  change, catalog replacement, or store reset.
* [Pudding GPU synchronization](https://github.com/daisukiKaffuChino/UniXNU-pudding/blob/6571dfc1220614027e09e4a82239955628343cc5/README.md)
  is for direct DPU scanout. Myron retains its producer gate before conversion
  and its own panel timings. A short wait outside the submission lock is
  capped at one 100 microsecond delay per positive wait request.
* [AdrenoMetal row alignment](https://github.com/UniXNU/AdrenoMetal/commit/e0d8c3c90323e7f52f6464d585a1d4d401bbd300)
  is adapted to the pinned runtime. Both IOSurface queries return 16.
  The rules for linear textures over ordinary buffers remain unchanged.

## Build boundaries and checks

The source selected for #235 includes whole-frame timing, a count of short returns from
a dark grid or an explicit blank, per-client mapping counters, large
optional BO allocation changes, and the four SQLite reply paths. Compare
the display and GPU timestamps from the same boot. An all-dark sample
can be intentional. No frames are withheld or logged.

The later root-directory check, top-level stock catalog event counters,
single-range descriptor change, short wait, and new Metal alignment are
follow-up source. Verify and promote the new signed producer before making
a package with all of them. A signed component from an older recipe cannot
be substituted.

The #235 macOS preflight stopped before compilation. Its changes still
need a complete phone build. A separate Intel producer compiles the new
Metal frontend. GPU owner peak MiB is relative to the assigned VA window.
A descriptor refusal keeps its timestamp, size and span count together
across successful retries. Each process name gets a separate error cursor
for the four available rows. The watchdog skips a contended diagnostic
write instead of waiting for a submission. These counters cannot establish
that a Vulkan initialization error coincided with an App Library swipe.

The original 24A446 inspection found 13 decodable HEIC files for 7565
and an iPhone collection index containing the default. The original store
checks the poster, posterMetadata, posterAttributes, posterRoles and
posterRoleMembership tables and reads version 2 from posterMetadata.
This marker is separate from SQLite user_version and the numbered
directories. On an offline checkpoint the collector applies committed WAL
frames to a bounded memory copy and checks the table names and the
version marker. If all five are ordinary tables, run quick_check on the
copy before testing whether poster has any rows. An unavailable, partial
or damaged model must never be classified as empty. A rollback journal, unreadable file, or oversized
snapshot prevents this check. The phone database is never opened by SQLite.

The recovery collector can embed myron-runtime/poster_checkpoint.py. Call
phone_catalog on the OS wallpaper directory and checkpoint_info on each
numbered database and optional WAL. The latter checks salt and rolling
checksums, stops at the first incomplete or stale frame, and reports the
page-one fields only through the last commit. The main header is reported
separately. A file above the 1 MiB WAL bound is explicitly marked. Neither
SQL nor row contents are exported. A valid prefix is insufficient to prove
model health.

A migration can return false and still be followed by the setup message.
On 24A446 check the return status independently of the error object. Version
59 checks the directories. Subsequent versions also check a regular file
before opening and validating the database. The version marker and an
empty poster table can coexist. An empty table by itself does not prove a
failure to read file attributes. Confirm that the SQLite probe reached the
expected file before attributing a migration failure to that path.

The failure format names the target version first and the failed iteration
second. A failure with target 61 and iteration 59 has not reached the
regular SQLite file test. During iteration 59 the three directory URLs
must be readable and report NSURLFileProtectionNone. Do not correlate a
persisted migration failure with a kernel capture without matching boots.

The poster masks summarize replies for the entire boot, across retries.
Bits 0 to 3 correspond to version 59, bits 4 to 7 to version 60, and bits
8 to 11 to version 61. In each group the low to high bits represent the
version directory, Extensions, GalleryCache and main database. Ignore
the database bit in 59. Access and missing-attribute masks cover the
three directories. The attr and fd masks distinguish effective class D
from other successful replies. Both can appear for one path. Missing
bits mean no matching observation. They cannot establish the value of a
cached Foundation property or the order of the probes.

Test the default entry on the existing Data volume. Observe the wallpaper
after unlock and swipe in and out of App Library. Confirm the store stays
open, check which phone manifests and image layers are requested, and
compare the handoff counters on the same boot. No device result has been
recorded yet for these changes.

## GPU status during the same boot

The #233 log contains 1,672 GetStatus calls, all unsupported. Turnip
accepts that result when no counters are attached. The myron publisher
now attaches the existing ABI counters to every admitted client. The
single non-recoverable VM, submit engine and ring share a monotonic
device-loss indication. The first poisoned state observed during a
status query counts once. Timeouts do not count. No hardware suspend
or recovery events have been wired yet. This does not diagnose the cause
of an individual failed surface mapping or App Library flash.

## Metal verification

The candidate comes from [userspace run 95](https://github.com/yuwenhua653/UniXNU/actions/runs/49260852350)
at revision `ff2f6cf5175fb6ea5507d14137fc2c233f1499f9`. Check the
archive against Actions SHA-256
`81e64dc141e5627783e50285ed87d2d7593518d157c3f2d73594f4b1bb233681`
and the source manifest reconstructed from this checkout. Select the
component only after all signature, helper and package checks pass.
