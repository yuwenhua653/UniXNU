# Myron iOS 27 input, presentation and wallpaper checks

## Home from an application

Test an upward flick from the bottom centre and a longer diagonal swipe.
Also scroll from inside a list, tap a bottom tab, use the keyboard and pinch
with two fingers. Only a deliberate bottom swipe should return Home.
The original HID reports still reach the application before the separate
Home pulse on lift. In-app scrolling by itself does not prove a sensor fault.

The normal start zone remains the bottom 72 panel pixels, inset 120 pixels
at both sides. An upward movement of at least 96 pixels in 350 ms can now
qualify when it stays straight and ends close to its highest point. A long
swipe can travel 120 to 240 pixels sideways if vertical travel is at least
1.5 times that distance when outside the original corridor.

On a 3683 v2 stream a first MOVE following a clean single-contact release
can recover a missed DOWN in a narrow central band. It requires at least
40 ms after the previous lift, an upward movement of 200 pixels in 450 ms,
limited lateral motion and a matching release. An error, retry or second
finger disarms this recovery. Check the edge counters for short, sideways,
expired or cancelled attempts and for quick, angled and recovered matches.
Bottom starts include taps. A press and release confirm delivery to HID,
not an application transition.

## Two-layer 7565 test

This is an original, static diagnostic background. It preserves the system
catalog and reads both CAMLs from the sealed volume. A private directory on
Data holds the two rewritten documents, the light and dark PNGs and eleven
transparent foreground entries. Only checked source documents can be
rewritten. The two read-only unions are mounted separately. An error in the
second mount can leave the first in place until reboot. Booting the previous
image or selecting the stock path with `myron-wp-stock=1` leaves these views
unmounted. No selection database reset is needed.

Check both the lock screen and the home screen for blue and violet arcs.
Look for `err=0 B=5/0 F=5/0` before interpreting visual results. The
`poster_art` masks identify successful opens. Reader bits 1, 2, 4, 8, 16
and 32 cover PosterBoard, SpringBoard, backboardd, MercuryPoster, other
eligible clients and CollectionsPoster respectively. The two possible
background slots cover mask 0x3 and the eleven foreground slots cover
0x7ff. A renderer can use only part of the set. A forwarded open may show
up in both the union and backing rows. Never add the two counts.

The 64 KiB cap covers the PNGs. A separate kernel linker constraint requires
a contiguous, aligned placement for the text and constants amid existing
extensions. Free space in the FAT container alone is insufficient.

## GPU and display

The two values in `gpu_owner qi` count successful Query and GetDeviceInfo
replies per tracked owner, each saturating at 255. They distinguish a
connection that never received the device parameters from a later startup
failure. An open does not establish a working Vulkan device. The signed
Metal component and the wire interface stay unchanged.

Compare Calculator launch, a calculator operation, returning Home and
entering App Library in the same boot. The display counters distinguish
a known pending fence, failure to acquire the lock and an unknown result.
None permits showing a frame early. A dark sample can be intentional.
Fragmented imports now share barriers for at most 64 pages at a time,
while preserving each page's cache operations and physical address.

Run `python3 tests/test_myron_wallpaper_overlay.py -v` and the native
source checks before device testing. The host fixtures use synthetic
documents. Actual panel output and user interaction require a phone.
