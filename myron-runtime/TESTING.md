# Running the host tests

Run these from the repository root with Python 3, a C compiler and the
platform digest library available.

```sh
python3 tests/test_myron_wallpaper_catalog.py -v
python3 tests/test_myron_wallpaper_overlay.py -v
python3 myron-runtime/test_gpu_addon_mount.py
```

The overlay suite builds temporary synthetic fixtures, tests the PNG size
limit and compiles the installer against host stubs. It also checks that an
invalid edit or missing embedded asset fails validation. The tests do not
open a phone or need a firmware image.

A queued macOS job with no runner and no executed steps gives no compiler
result. Check host allocation separately from the outcome of the tests.
