# SPDX-License-Identifier: MIT
"""Stage the fixed P11U public metadata and a read-only, in-kernel UFS reader."""
from pathlib import Path
import shutil

import wlan_firmware

ORDER = ('bd_p11u.elf', 'regdb_xiaomi.bin', 'qdss_trace_config_v2.cfg',
         'aux_ucode20.elf', 'phy_ucode20.elf', 'amss20.bin')


def manifest(files):
    if set(files) != set(ORDER) or wlan_firmware.MODEM_SIZE != 160 * 1024 * 1024:
        raise ValueError('Unexpected P11U firmware inventory')
    ranges = []
    rows = []
    for name in ORDER:
        offset, size, digest = files[name]
        raw = bytes.fromhex(digest)
        end = offset + ((size + 4095) & ~4095)
        if (len(raw) != 32 or digest != raw.hex() or offset <= 0 or offset % 4096 or
                size <= 0 or end > wlan_firmware.MODEM_SIZE or
                any(offset < b and a < end for a, b in ranges)):
            raise ValueError('Invalid P11U modem file bounds or SHA-256')
        ranges.append((offset, end))
        rows.append('    {"peach/%s",%du,%du,{%s}},' % (
            name, offset // 4096, size, ','.join('0x%02x' % v for v in raw)))
    total = sum(b - a for a, b in ranges)
    if total != 7835648:
        raise ValueError('Unexpected verified snapshot size')
    return ('// Generated board constants. No firmware is compiled into the kernel.\n'
            'static constexpr unsigned cacheBytes = %du;\n' % total +
            'static constexpr File files[] = {\n' + '\n'.join(rows) + '\n};\n')


def apply(u, replace):
    here = Path(__file__).resolve().parent
    (u / 'MyronWlanManifest.h').write_text(manifest(wlan_firmware.FILES))
    shutil.copyfile(here / 'MyronWlanFirmware.h', u / 'MyronWlanFirmware.h')
    replace(u / 'MyronUfsProbe.cpp', '#include "MyronWlan.h"',
            '#include "MyronWlan.h"\n#include "MyronWlanFirmware.h"')
