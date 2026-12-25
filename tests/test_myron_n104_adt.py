#!/usr/bin/env python3
"""Exercise both N104AP ADT paths with host-only keys and the production generator."""
import argparse
import copy
from pathlib import Path
import subprocess
import sys
import tempfile
import tomllib

EXPECTED = {
    'graphics-featureset-class': b'APPLE6\0',
    'graphics-featureset-fallbacks': b'APPLE5:APPLE4:APPLE3:APPLE3v1:APPLE2:APPLE1:GLES2,0\0',
    'artwork-dynamic-displaymode': b'0\0',
    'artwork-display-gamut': b'sRGB\0',
}
CHOSEN = '/device-tree/chosen'
PRODUCT = '/device-tree/product'
ROOT_UUID = '00000000-0000-4000-8000-000000000001'

def check_nodes(after, before):
    assert list(after) == list(before)
    assert after['/device-tree/arm-io/wlan'] == {'name': b'wlan\0', 'compatible': b'qcom,cnss-peach\0'}
    assert set(after[PRODUCT]) - set(before[PRODUCT]) == set(EXPECTED)
    for k, value in EXPECTED.items():
        assert after[PRODUCT].pop(k) == value, k
    for tree in (before, after):
        seed = tree[CHOSEN].pop('random-seed')
        assert len(seed) == 256 and any(seed)
        assert tree[CHOSEN]['display-scale'] == (3).to_bytes(4,'little')
        assert tree[PRODUCT]['artwork-scale-factor'] == (2).to_bytes(4,'little')
        assert tree[PRODUCT]['artwork-device-subtype'] == (1792).to_bytes(4,'little')
        assert tree[PRODUCT]['compatible-device-fallback'] == b'iPhone11,8\0'
    assert before == after

def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--device',type=Path,required=True)
    p.add_argument('--upstream',type=Path,required=True)
    args = p.parse_args()
    device, upstream = args.device.resolve(), args.upstream.resolve()
    soc = device.parent/'sm8850'
    sys.path[:0] = [str(device), str(upstream/'scripts')]
    from unixnu.profiles import merge
    from unixnu.devicetree import generate
    from payload_adt import parse, validate
    settings = {}
    for f in (upstream/'profiles/arch/arm64e/profile.toml', soc/'soc.toml',
              device/'upstream-overlay/profiles/os/ios-27.0.1-24A446-iphone12-1/profile.toml', device/'board.toml'):
        settings = merge(settings, tomllib.loads(f.read_text()))
    assert 'cpus=2' in settings['payload']['kernel_args']
    with tempfile.TemporaryDirectory() as tmp:
        dtb = Path(tmp)/'hardware.dtb'
        subprocess.run(['dtc','-I','dts','-O','dtb','-i',str(soc/'dts'),'-o',str(dtb),str(device/'dts/myron.dts')],check=True)
        for root in (False, True):
            config = copy.deepcopy(settings)
            if root:
                config['payload']['adt'].update(root_match_volume_uuid=ROOT_UUID,
                    packed_data_ramdisk=True,persistent_data=True)
            baseline = copy.deepcopy(config)
            for key in EXPECTED:
                del baseline['adt']['product']['string'][key]
            def make(profile):
                return generate(dtb, profile, unique_chip_id='1', data=root, trust=root, addon=root)
            before, after = make(baseline), make(config)
            check_nodes(parse(after),parse(before))
            checked = validate(after,before,ROOT_UUID if root else None,addon=root)
            assert checked['hardware_nodes_matched'] == 13 and checked['boot_cpu_limit'] == 2
            assert checked['owned_memory_bytes'] == 0x100000000
            assert len(after)-len(before)==216
            for key in EXPECTED:
                bad = parse(after)
                bad[PRODUCT][key] = bytes(4) if key=='artwork-dynamic-displaymode' else b'invalid\0'
                try:
                    check_nodes(bad,parse(before))
                except AssertionError:
                    continue
                raise AssertionError('Wrong resource accepted: '+key)
            print('PASS myron ADT root=%s bytes=%d -> %d 4 product strings, 13 hardware nodes including Myron WLAN' %
                  (root,len(before),len(after)))

if __name__ == '__main__':
    main()
