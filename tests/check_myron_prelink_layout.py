#!/usr/bin/env python3
"""Apply the exact board prelink series and exercise layout rejection cases."""
import argparse
import json
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory


def check_constant_pad(device, xnu):
    """Compile the staged libsa patch against page profiles before a full relink."""
    patches = device / 'patches/xnu'
    patch = patches / 'myron-4k-constant-pad.patch'
    if (patches / 'series').read_text().splitlines().count(patch.name) != 1:
        raise ValueError('Missing or duplicated Myron 4K pad patch')
    with TemporaryDirectory() as root:
        src = Path(root) / 'libsa/lastkerneldataconst.c'
        src.parent.mkdir()
        shutil.copyfile(xnu / 'libsa' / src.name, src)
        subprocess.run(['git', 'apply', str(patch.resolve())], cwd=root, check=True)
        header = Path(root) / 'mach/vm_param.h'
        header.parent.mkdir()
        header.write_text('typedef unsigned char uint8_t;\n'
                          'typedef unsigned long vm_size_t, vm_offset_t;\n'
                          '#define PAGE_MIN_SIZE 4096\n#define PAGE_MAX_SIZE 16384\n')
        with src.open('a') as out:
            out.write('\n_Static_assert(sizeof(data_const_padding) == EXPECTED, "guard size");\n')
        for flags, size in (([], 4096), (['-DARM_PGSHIFT=12'], 4096),
                            (['-D__ARM_16K_PG__=1'], 16384), (['-DARM_PGSHIFT=14'], 16384),
                            (['-DXNU_MONITOR=1'], 16384), (['-DCONFIG_SPTM=1'], 16384)):
            subprocess.run(['cc', '-std=gnu11', '-fsyntax-only', '-Werror', '-Wundef',
                            '-D__arm64__=1', '-I', root, *flags, f'-DEXPECTED={size}', src],
                           check=True)
    print('PASS Myron 4K constant padding and unchanged 16K/monitor profiles')


def check_network_imports(device, xnu):
    """Check the reconstructed fixture against the pinned XNU export lists before LTO."""
    runtime = Path(__file__).resolve().parents[1] / 'myron-runtime'
    bindings = json.loads((runtime / 'network-24A446-bindings.json').read_text())
    fixture = json.loads((device / 'fixtures/fileset-24A446-iphone12-1-symbols.json').read_text())
    if bindings['inputs'] != fixture['inputs'] or len(bindings['functions']) != 18:
        raise ValueError('Incomplete networking imports for the pinned iPhone kernel')
    exports = set()
    for filename in ('BSDKernel.exports', 'BSDKernel.arm64.exports', 'Private.exports'):
        exports.update((xnu / 'config' / filename).read_text().splitlines())
    for row in bindings['functions']:
        name = row['native_symbol']
        if name not in exports or fixture['functions'].count(row) != 1:
            raise ValueError(f'Missing XNU export or staged networking binding: {name}')
    print('PASS: 18 reviewed IONetworkingFamily imports staged and exported by XNU')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--device', required=True, type=Path)
    parser.add_argument('--xnuprelink', required=True, type=Path)
    parser.add_argument('--xnu', type=Path)
    args = parser.parse_args()
    if args.xnu:
        check_network_imports(args.device, args.xnu)
        check_constant_pad(args.device, args.xnu)
    tool = args.xnuprelink.resolve()
    revision = subprocess.check_output(['git', '-C', str(tool), 'rev-parse', 'HEAD'], text=True).strip()
    if revision != 'b74ed7c74a07f0eb5f81089c660905ecc4cabb7f':
        raise SystemExit('Unexpected XnuPrelink revision')
    patches = sorted((args.device/'patches/xnuprelink').glob('*.patch'))
    if not patches or patches[-1].name != 'zzzzz-constant-marker.patch':
        raise SystemExit('Missing final constant-marker patch')
    for patch in patches:
        command = ['git', '-C', str(tool), 'apply']
        if subprocess.run(command + ['--reverse', '--check', str(patch.resolve())], capture_output=True).returncode:
            subprocess.run(command + ['--check', str(patch.resolve())], check=True)
            subprocess.run(command + [str(patch.resolve())], check=True)
    subprocess.run([sys.executable, '-m', 'unittest', 'test_fileset_layout', '-v'], cwd=tool, check=True)


if __name__ == '__main__':
    main()
