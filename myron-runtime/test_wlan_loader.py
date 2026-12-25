#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Exercise the actual staged UFS firmware reader on synthetic 4K GPT disks."""
import argparse
import hashlib
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

import wlan_firmware
import wlan_loader


def between(src, first, following):
    start = src.index(first)
    return src[start:src.index(following, start)]


def check(ufs, cxx):
    runtime = Path(__file__).resolve().parent
    upstream = ufs / 'upstream'
    layout = (upstream / 'RootLayout.h').read_text()
    commands = (upstream / 'RootCommands.h').read_text()
    common = between(layout, 'static uint32_t le32 (', '// Find the root partition')
    common += between(commands, 'static uint32_t loadBe32 (', '// Issue the UPIU')
    read4k = between(commands, 'static IOReturn hostRead4k (', '// ---- Persistent store')
    prod = wlan_loader.manifest(wlan_firmware.FILES)
    if (ufs / 'MyronWlanManifest.h').read_text() != prod:
        raise AssertionError('staged firmware inputs differ')
    if (ufs / 'MyronWlanFirmware.h').read_bytes() != (runtime / 'MyronWlanFirmware.h').read_bytes():
        raise AssertionError('staged reader differs')
    if (ufs / 'MyronUfsProbe.cpp').read_text().count('#include "MyronWlanFirmware.h"') != 1:
        raise AssertionError('loader not included once in the root transport')
    synthetic = {}
    for index, name in enumerate(wlan_loader.ORDER):
        off, size, _ = wlan_firmware.FILES[name]
        digest = hashlib.sha256(bytes([0x31 + index]) * size).hexdigest()
        synthetic[name] = off, size, digest
    for off in (1, 0, synthetic['amss20.bin'][0], wlan_firmware.MODEM_SIZE - 4096):
        bad = dict(synthetic)
        bad['bd_p11u.elf'] = (off,) + synthetic['bd_p11u.elf'][1:]
        try:
            wlan_loader.manifest(bad)
        except ValueError:
            pass
        else:
            raise AssertionError('bad firmware range accepted')

    with TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        (tmp / 'MyronWlanFirmware.h').write_bytes((ufs / 'MyronWlanFirmware.h').read_bytes())
        (tmp / 'MyronWlanManifest.h').write_text(wlan_loader.manifest(synthetic))
        (tmp / 'layout.inc').write_text(common)
        (tmp / 'read4k.inc').write_text(read4k)
        binary = tmp / 'reader'
        subprocess.run([cxx, '-std=c++17', '-Wall', '-Wextra', '-Werror',
                        '-fsanitize=address,undefined', '-fno-sanitize-recover=all',
                        '-I', tmp, '-I', upstream, runtime/'test_wlan_loader.cpp',
                        '-o', binary] + (['-lcrypto'] if sys.platform != 'darwin' else []), check=True)
        subprocess.run([binary], env=dict(os.environ, ASAN_OPTIONS='detect_leaks=0'), check=True)


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--device', type=Path, required=True)
    p.add_argument('--cxx', default='c++')
    a = p.parse_args()
    check(a.device.resolve().parent/'sm8850/drivers/NativeUfs', a.cxx)
