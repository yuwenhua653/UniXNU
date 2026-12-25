#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Verify generated host tables and reject incompatible SM8850 board inputs."""
import argparse
from hashlib import sha256
from pathlib import Path
import re
import struct
import subprocess
import sys
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'myron-runtime'))
import wlan_board as board


# Big-endian u32 arrays independently normalized from UniXNU-pudding
# 7c04be091a1ebf5809296b5d782ce7f0b391f77b/scripts/vendor/wcn7860/NezhaPcieData.h.
TABLES = (
    ('wifi_phy_seq', 597, '190dcf011d565e98c61b35212c16e2486d4ec166e5341aae868870c2e6ca9224'),
    ('wifi_sm_seq', 13, 'b27cbcd5cf34bbcce71d872a467d10258440f98d49a8af1b24f412bc8fe9ad77'),
    ('wifi_sm_branch', 7, 'a1c837526f0823ce653f116ca8706201f8d1ca3cdf2943007935065251f6075c'),
)


def reject(func, *args):
    try:
        func(*args)
    except ValueError:
        return
    raise AssertionError('Unreviewed input accepted')


def check(dtb, cnss, cc):
    source = board.build_header(dtb, cnss)
    for symbol, count, digest in TABLES:
        section = source.split(symbol, 1)[1].split('=', 1)[1].split(';', 1)[0]
        cells = [int(tok, 0) for tok in re.findall('0x[0-9a-f]+|[0-9]+', section)]
        assert len(cells) == count
        assert sha256(struct.pack(f'>{count}I', *cells)).hexdigest() == digest
    with TemporaryDirectory() as tmp:
        directory = Path(tmp)
        (directory / 'NezhaPcieData.h').write_text(source, encoding='ascii')
        subprocess.run([cc, '-std=c11', '-Wall', '-Wextra', '-Werror', '-fsyntax-only',
                        '-I', str(directory), '-x', 'c', '-'], check=True, text=True, input='''
#include <stdint.h>
#include "NezhaPcieData.h"
#include "NezhaPcieData.h"
_Static_assert(NEZHA_PCIE_CRM_COMMON_PA == 0x1d05e00ull, "CRM");
_Static_assert(NEZHA_PCIE_CRM_COMMON_BYTES == 512, "CRM extent");
_Static_assert(sizeof(wifi_phy_seq) == 199*3*4, "PHY");
_Static_assert(sizeof(wifi_sm_seq) == 13*4 && sizeof(wifi_sm_branch) == 7*4, "SM");
int check_first(void) {return wifi_phy_seq[0][0] == 0x1440 && wifi_sm_seq[0] && wifi_sm_branch[0];}
''')
    reject(board.build_header, dtb[:-1], cnss)
    reject(board.build_header, dtb, cnss.replace(b'0x110E', b'0x110D'))
    reject(board._nodes, bytes(40) + dtb[40:])
    nodes = board._nodes(dtb)
    reject(board._generate, nodes, cnss.replace(b'&tlmm 16 ', b'&tlmm 17 '))
    reject(board._generate, nodes, cnss.replace(b'1876000 ', b'1877000 '))
    reject(board._generate, nodes, cnss.replace(b'&S7F>', b'&S8F>'))
    pcie = nodes[board.PCIE]
    u32 = lambda value: struct.pack('>I', value)
    for node, prop, bad in (
            ('', 'qcom,msm-id', u32(0x294) + u32(0x10000)),
            (board.PCIE, 'qcom,pcie-phy-ver', u32(900)),
            (board.PCIE, 'iommu-map', pcie['iommu-map'][:-8] + u32(0x60) + u32(1)),
            (board.PCIE, 'qcom,phy-sequence', pcie['qcom,phy-sequence'][:-8 * 12]),
            (board.PCIE, 'qcom,phy-sequence', u32(0x2000) + pcie['qcom,phy-sequence'][4:]),
            (board.SMMU, 'reg', bytes(16)),
            (board.RSC, 'reg', bytes(48)),
            (board.CRM, 'reg', bytes(96))):
        updated = {**nodes, node: {**nodes[node], prop: bad}}
        reject(board._generate, updated, cnss)
    print('PASS Myron stock Canoe v2 PCIe0, 199 PHY, 13 SM, 7 branch, SID 0x1401, CNSS wiring')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--cache', type=Path)
    parser.add_argument('--cc', default='cc')
    args = parser.parse_args()
    check(*board.fetch_inputs(args.cache), args.cc)
