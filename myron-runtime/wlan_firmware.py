#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Offline WCN7860 inputs for the mainland Myron OS4.0.6.0 modem image.

Default is verify-only. With --stage and --wlfw, produce a private input tree
for a future driver build. No install, network, partition or hardware access.
The read-only registry probe does not need (and cannot load) these binaries.
"""
import argparse
import hashlib
from pathlib import Path
from tempfile import TemporaryDirectory

# Published sizes and fingerprints identify the exact contiguous FAT16 extents
# in image/peach. Other modem builds must be walked and reviewed separately.
MODEM_SIZE = 167772160
MODEM_SHA = '03e3e9048e37b0a30b5155b2b9a6ffdc901a75f5552de6dbac0fcc1abb0a1e67'
FILES = {
    'amss20.bin': (126963712, 7319616, '8d0ac09be5489393ed23c19ace3ea9e44ceff5e29c4bb75ea3d22acf26d92e8f'),
    'phy_ucode20.elf': (115232768, 290816, '17ccd5c6c6867957f71e00b92d20a73b0129463eb2895c17d3a604abaa3b8042'),
    'aux_ucode20.elf': (122966016, 61440, '0bfe920400418e6339d72117f1d01c20843c09124a11e5b0cf41e94c54ac885e'),
    'bd_p11u.elf': (114053120, 125352, '9d36057aac5be23d57bad28dd5117ad6a2da1501b3553139f2103c000744e44d'),
    'regdb_xiaomi.bin': (118935552, 24278, '4145c2920063eea376f95402990d5dd9293607a4675daf3dffd176faad257739'),
    'qdss_trace_config_v2.cfg': (134713344, 6245, '4683d8683437a11172723dc5820801aaaf5eb082336875a7664142582cc90cbb'),
}

# daisukiKaffuChino/UniXNU-pudding @ 7c04be091a1ebf5809296b5d782ce7f0b391f77b
# scripts/vendor/wcn7860/PeachWlfw.c (GPL-2.0-only). Leave the original intact.
WLFW_BLOB = '9886e440acbece6f4024bc73b26c0b4703a962c8'
# yuwenhua653/android_kernel_xiaomi_sm8850-modules @ 97523c573dc8307dacb1f1a35db754a649209795
# qcom/opensource/wlan/platform/cnss2/qmi.c. Only handle the non-GF, 0xff
# board-id path. The caller must already have checked the P11U CN platform,
# absence of a DT BDF override, PCI 17cb:110e and the actual silicon revision.
SELECTION = '''    /* Myron CN P11U profile. Never use a different board as a fallback. */
    if (w->board_id != 0xffu || (w->chip_id & 0x10u)) return PeachWlfwRejected;
    WTRY(download_bdf(w, "peach/regdb_xiaomi.bin", 4));
    WTRY(download_bdf(w, "peach/bd_p11u.elf", 1));
'''


def profile(raw):
    raw = raw.replace(b'\r\n', b'\n')
    blob = b'blob %d\0' % len(raw) + raw
    if hashlib.sha1(blob).hexdigest() != WLFW_BLOB:
        raise ValueError('Unexpected PeachWlfw source revision')
    text = raw.decode('utf8')
    start = text.index('    /* Try Pudding/Xiaomi board-specific')
    end = text.index('    w->phase = 5;', start)
    return (text[:start] + SELECTION + text[end:]).encode('utf8')


def verified_files(path):
    if not path.is_file() or path.stat().st_size != MODEM_SIZE:
        raise ValueError('Expected the raw mainland Myron OS4.0.6.0 modem.img')
    contents = {}
    with path.open('rb') as stream:
        digest = hashlib.sha256()
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(block)
        if digest.hexdigest() != MODEM_SHA:
            raise ValueError('Wrong modem image or version')
        for name, (offset, size, expected) in FILES.items():
            stream.seek(offset)
            data = stream.read(size)
            if len(data) != size or hashlib.sha256(data).hexdigest() != expected:
                raise ValueError('Invalid firmware component: ' + name)
            contents[name] = data
    return contents


def stage(directory, files, source):
    if directory.exists() or directory.is_symlink():
        raise FileExistsError('Use a new private directory')
    repo = Path(__file__).resolve().parent.parent
    if directory.resolve().is_relative_to(repo):
        raise ValueError('Do not stage proprietary firmware inside the source tree')
    with TemporaryDirectory(dir=directory.parent) as temp:
        out = Path(temp) / 'private'
        subtree = out / 'wcn7860' / 'peach'
        subtree.mkdir(parents=True)
        for name in FILES:
            (subtree / name).write_bytes(files[name])
        (out / 'PeachWlfw.c').write_bytes(source)
        out.rename(directory)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('modem', type=Path)
    parser.add_argument('--wlfw', type=Path, help='Original PeachWlfw.c from the pinned Pudding tree')
    parser.add_argument('--stage', type=Path, help='Optional new private directory, outside the checkout')
    args = parser.parse_args()
    if args.stage and not args.wlfw:
        parser.error('--stage requires --wlfw')
    files = verified_files(args.modem)
    print('PASS Myron CN Peach v2 modem image and six WLAN files, including P11U BDF')
    if args.wlfw:
        source = profile(args.wlfw.read_bytes())
        print('PASS pinned WLFW source and mainland board selection')
        if args.stage:
            stage(args.stage, files, source)
            print('Staged local build inputs only. No driver has been started or installed.')


if __name__ == '__main__':
    main()
