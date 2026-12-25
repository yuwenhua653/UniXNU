#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Generate the Peach host's PCIe tables from the stock Myron Canoe v2 DTB.

Use the Myron Android CNSS overlay for board wiring only. Its separate
191-entry PHY v900 base is different from the 199-entry stock v1200 PHY.
No Android kernel driver, firmware, live device state or addresses from
private captures are needed.
"""
from hashlib import sha256
from pathlib import Path
import struct
import time
import urllib.request


SOURCES = (
    ('Typeun/myron-device', 'd9b6be4d75f5a8169aee65b02bb23cd88968c1eb',
     'inputs/canoe.dtb', 581416,
     '42a2257670e909f82540c3a156444f17f50644702363a6b0f747b1d48e3aa61b'),
    ('yuwenhua653/android_kernel_xiaomi_sm8850-devicetrees',
     'e4d262f5c6bc844bf2ae426bf61e86cef9c30680',
     'qcom/wlan/canoe-peach-cnss.dtsi', 6615,
     '7688bb9300455f1fad2de37a54306e16ecba9dfbd1355b9bd00bad17eb3914b5'),
)

PCIE = '/soc/pcie@1c00000'
CRM = '/soc/crm@1d01000'
RSC = '/soc/rsc@18900000'
SMMU = '/soc/apps-smmu@15000000'
TLMM = '/soc/pinctrl@f000000'
CMDDB = '/reserved-memory/aop_cmd_db_region@81c60000'


def _verify(spec, raw):
    if len(raw) != spec[3] or sha256(raw).hexdigest() != spec[4]:
        raise ValueError('Unexpected Myron board input: ' + spec[2])


def fetch_inputs(cache=None):
    """Read two pinned public inputs. An optional directory is a read-only offline source."""
    result = []
    for spec in SOURCES:
        repo, commit, path, size, _ = spec
        if cache is not None:
            with (Path(cache) / Path(path).name).open('rb') as fp:
                raw = fp.read(size + 1)
        else:
            url = f'https://raw.githubusercontent.com/{repo}/{commit}/{path}'
            for attempt in range(3):
                try:
                    with urllib.request.urlopen(url, timeout=30) as fp:
                        raw = fp.read(size + 1)
                    break
                except OSError:
                    if attempt == 2:
                        raise
                    time.sleep(1 << attempt)
        _verify(spec, raw)
        result.append(raw)
    return tuple(result)


def _nodes(dtb):
    # A small FDT v17 reader for the hash-checked input. Scope the collected
    # properties to the PCIe path and power resources used by the host.
    magic, size, pos, names, _, version, _, _, nlen, slen = struct.unpack_from('>10I', dtb)
    end = pos + slen
    if (magic != 0xd00dfeed or size != len(dtb) or version != 17 or
            not 40 <= pos < end <= names or names + nlen > size):
        raise ValueError('Invalid Myron FDT header')
    nodes, stack = {}, []
    props = None
    while pos + 4 <= end:
        token, = struct.unpack_from('>I', dtb, pos)
        pos += 4
        if token == 1:
            stop = dtb.index(0, pos, end)
            stack.append(dtb[pos:stop].decode('ascii'))
            pos = (stop + 4) & ~3
            path = '/'.join(stack)
            props = None
            if (path in ('', PCIE, CRM, RSC, SMMU, TLMM, CMDDB)
                    or path.startswith(RSC + '/drv@2/rpmh-regulator-')):
                if path in nodes:
                    raise ValueError('Duplicate board node')
                nodes[path] = props = {}
        elif token == 2 and stack:
            stack.pop()
            props = nodes.get('/'.join(stack))
        elif token == 3 and stack and pos + 8 <= end:
            length, name = struct.unpack_from('>II', dtb, pos)
            pos += 8
            if pos + length > end or name >= nlen:
                raise ValueError('Invalid FDT property')
            if props is not None:
                key = dtb[names + name:dtb.index(0, names + name, names + nlen)].decode('ascii')
                if key in props:
                    raise ValueError('Duplicate board property')
                props[key] = dtb[pos:pos + length]
            pos = (pos + length + 3) & ~3
        elif token == 4:
            continue
        elif token == 9 and not stack and pos == end:
            return nodes
        else:
            raise ValueError('Invalid FDT token or nesting')
    raise ValueError('Unterminated FDT')


def _generate(nodes, cnss):
    def cells(node, field):
        data = nodes.get(node, {}).get(field)
        if not data or len(data) % 4:
            raise ValueError(f'Missing cells {node}/{field}')
        return struct.unpack(f'>{len(data) // 4}I', data)

    def check(node, field, expected):
        if cells(node, field) != expected:
            raise ValueError(f'Myron DT mismatch {node}/{field}')

    check('', 'qcom,msm-id', (0x294, 0x20000))
    check(SMMU, 'reg', (0, 0x15000000, 0, 0x100000))
    check(CMDDB, 'reg', (0, 0x81c60000, 0, 0x20000))
    if cells(RSC, 'reg')[-4:] != (0, 0x18920000, 0, 0x10000):
        raise ValueError('Unexpected DRV2 aperture')
    if cells(TLMM, 'reg')[:2] != (0, 0xf000000):
        raise ValueError('Unexpected TLMM base')
    smmu, = cells(SMMU, 'phandle')
    tlmm, = cells(TLMM, 'phandle')
    check(PCIE, 'iommu-map', (0, smmu, 0x1400, 1, 0x100, smmu, 0x1401, 1))
    check(PCIE, 'qcom,smmu-sid-base', (0x1400,))
    check(PCIE, 'perst-gpio', (tlmm, 102, 0))
    check(PCIE, 'wake-gpio', (tlmm, 104, 0))
    check(PCIE, 'qcom,pcie-clkreq-pin', (103,))
    check(PCIE, 'qcom,target-link-speed', (3,))
    check(PCIE, 'qcom,pcie-phy-ver', (1200,))
    check(PCIE, 'qcom,phy-status-offset', (0x414,))
    check(PCIE, 'qcom,phy-status-bit', (7,))
    check(PCIE, 'qcom,ep-latency', (10,))
    check(PCIE, 'reg', (0, 0x1c00000, 0, 0x3000, 0, 0x1c06000, 0, 0x2000,
                        4, 0, 0, 0x10000000, 4, 0xf20, 0, 0xa8,
                        4, 0x10000000, 0, 0x1000, 0, 0x1d07000, 0, 0x7000))
    if cells(CRM, 'reg')[-4:] != (0, 0x1d05e00, 0, 0x200):
        raise ValueError('Unexpected PCIe CRM common window')
    if nodes[PCIE].get('qcom,drv-name') != b'cesta\0':
        raise ValueError('Missing PCIe CESTA')

    # The overlay supplies wiring and minimum voltages for the CNSS vote.
    # The runtime must still resolve the resources from the local command DB.
    expected = ['compatible = "qcom,cnss-peach";', 'supported-ids = <0x110E>;',
                'qcom,wlan-rc-num = <0>;', 'qcom,sw-ctrl-gpio = <&tlmm 18 0>;',
                'qcom,wlan-sw-ctrl-gpio = <&tlmm 19 0>;', 'wlan-en-gpio = <&tlmm 16 0>;',
                'wlan-host-sol-gpio = <&tlmm 204 0>;', 'wlan-dev-sol-gpio = <&tlmm 205 0>;',
                'qcom,iommu-geometry = <0x0 0x88000000 0x0 0x28010000>;']
    for role, resource, mv in (('io12', 'L3G_E0', 1200), ('ant-share', 'L3K_E1', 1200),
                               ('aon', 'L2G_E0', 1800), ('dig', 'S2J_E1', 892),
                               ('rfa1', 'S8F_E0', 1876), ('rfa2', 'S7F_E0', 1328),
                               ('cx', 'S1J_E1', 892)):
        node = RSC + '/drv@2/rpmh-regulator-' + resource.lower().replace('_', '-')
        if nodes.get(node, {}).get('qcom,resource-name') != resource.encode() + b'\0':
            raise ValueError('Unexpected regulator ' + role)
        expected.extend((f'vdd-wlan-{role}-supply = <&{resource.split("_")[0]}>;',
                         f'qcom,vdd-wlan-{role}-config = <{mv * 1000} '))
    if any(cnss.count(item.encode()) != 1 for item in expected):
        raise ValueError('Mismatched Peach CNSS wiring')

    phy = cells(PCIE, 'qcom,phy-sequence')
    seq = cells(PCIE, 'qcom,pcie-sm-seq')
    branch = cells(PCIE, 'qcom,pcie-sm-branch-seq')
    if (len(phy), len(seq), len(branch)) != (199 * 3, 13, 7):
        raise ValueError('Unexpected PCIe sequence lengths')
    lines = ['/* Generated from stock Myron Canoe v2. Compatibility names for the Peach host. */',
             '#pragma once', '#define NEZHA_PCIE_CRM_COMMON_PA 0x1d05e00ull',
             '#define NEZHA_PCIE_CRM_COMMON_BYTES 0x200u',
             'static const uint32_t wifi_phy_seq[][3] = {']
    for offset, value, delay in zip(phy[::3], phy[1::3], phy[2::3]):
        if offset & 3 or offset >= 0x2000 or delay > 10000:
            raise ValueError('Out-of-range PHY command')
        lines.append(f'    {{0x{offset:x}, 0x{value:x}, {delay}}},')
    lines.append('};')
    for name, values in (('wifi_sm_seq', seq), ('wifi_sm_branch', branch)):
        lines.append(f'static const uint32_t {name}[] = {{')
        lines.append('    ' + ', '.join(hex(v) for v in values))
        lines.append('};')
    return '\n'.join(lines) + '\n'


def build_header(dtb: bytes, cnss: bytes) -> str:
    _verify(SOURCES[0], dtb)
    _verify(SOURCES[1], cnss)
    return _generate(_nodes(dtb), cnss)


def fetch_header(cache=None) -> str:
    return build_header(*fetch_inputs(cache))
