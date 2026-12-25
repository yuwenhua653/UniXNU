#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Compile the actual staged state functions with a fault-injecting allocator."""
from pathlib import Path
from tempfile import TemporaryDirectory
import argparse
import subprocess


HEAD = r'''
#include <assert.h>
#include <errno.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "PeachNet.h"
#include "PeachWlfw.h"
int test_net_init(void);
void test_snapshot(void);
void test_read(void);
'''

HOST = r'''
_Static_assert(sizeof(wifi_wmi) == sizeof(PeachWmi), "WMI lvalue");
_Static_assert(sizeof(wifi_wlfw) == sizeof(PeachWlfw), "WLFW lvalue");
_Static_assert(sizeof(struct myron_wlan_storage) <= 100u * 1024u, "unexpected protocol growth");
static int allocations;
void *myron_wlan_zalloc(size_t bytes)
{
    assert(bytes == sizeof(struct myron_wlan_storage));
    assert(myron_wlan_state_init() == EALREADY);  // reentrant startup
    ++allocations;
    return allocations == 1 ? NULL : calloc(1, bytes);
}
static int clear_bytes(const void *p, size_t size)
{
    const unsigned char *v = p;
    for (size_t i = 0; i < size; i++) if (v[i]) return 0;
    return 1;
}
int main(void)
{
    assert(!myron_wlan_bss() && test_net_init() == ENOMEM);
    assert(myron_wlan_state_init() == ENOMEM && allocations == 1);
    assert(!myron_wlan_bss() && test_net_init() == ENOMEM);
    assert(!myron_wlan_state_init() && allocations == 2);
    assert(!test_net_init() && clear_bytes(myron_storage, sizeof(*myron_storage)));
    test_snapshot();
    memset(&wifi_wlfw, 0xa5, sizeof(wifi_wlfw));
    memset(&wifi_wmi, 0x5a, sizeof(wifi_wmi));
    test_read();
    assert(myron_wlan_state_init() == EALREADY && allocations == 2);
    RESET_WLFW
    assert(clear_bytes(&wifi_wlfw, sizeof(wifi_wlfw)));
    assert(!clear_bytes(&wifi_wmi, sizeof(wifi_wmi)));
    RESET_WMI
    assert(clear_bytes(&wifi_wmi, sizeof(wifi_wmi)));
    test_read();
    printf("PASS Myron Peach heap %zu bytes, failure, reentry, protocol reset and scan snapshot\n",
           sizeof(*myron_storage));
    free(myron_storage);  // host fixture shutdown, after all callbacks
    return 0;
}
'''

NET = r'''
_Static_assert(sizeof(net_bss) == sizeof(PeachWmiBss) * PEACH_WMI_BSS_ENTRIES, "scan array");
int test_net_init(void)
{
    NET_GUARD
    return 0;
}
void test_snapshot(void)
{
    for (unsigned i = 0; i < PEACH_WMI_BSS_ENTRIES; i++) {
        PeachWmiBss tmp = {0};
        tmp.frequency = 2400u + i;
        const PeachWmiBss *b = &tmp;
        SNAPSHOT_WRITE
    }
}
void test_read(void)
{
    for (unsigned index = 0; index < PEACH_WMI_BSS_ENTRIES; index++) {
        PeachWmiBss result = {0}, *out = &result;
        SNAPSHOT_READ
        assert(result.frequency == 2400u + index);
    }
}
'''


def _statement(text, marker):
    if text.count(marker) != 1:
        raise ValueError('Missing or duplicate Peach operation ' + marker)
    begin = text.index(marker)
    return text[begin:text.index(';', begin) + 1]


def check(main, peach, cc):
    host = main.read_text()
    net = (peach / 'PeachNet.c').read_text()
    state = host[host.index('/* Myron wired WLAN state */'):host.index('/* End Myron wired WLAN state */')]
    table = net[net.index('/* Myron scan storage */'):net.index('/* End Myron scan storage */')]
    worker = HOST.replace('RESET_WLFW', _statement(host, 'memset(&wifi_wlfw, 0, sizeof(wifi_wlfw))'))
    worker = worker.replace('RESET_WMI', _statement(host, 'memset(&wifi_wmi, 0, sizeof(wifi_wmi))'))
    scan = NET.replace('NET_GUARD', _statement(net, 'if (!myron_wlan_bss()) return ENOMEM'))
    scan = scan.replace('SNAPSHOT_WRITE', _statement(net, 'net_bss[i] = *b'))
    scan = scan.replace('SNAPSHOT_READ', _statement(net, '*out = net_bss[index]'))
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / 'worker.c').write_text(HEAD + state + worker)
        (root / 'network.c').write_text(HEAD + table + scan)
        subprocess.run([cc, '-std=c11', '-O2', '-Wall', '-Wextra', '-Werror',
                        '-fsanitize=undefined', '-fno-sanitize-recover=all', '-I', str(peach.resolve()),
                        'worker.c', 'network.c', '-o', 'state'], cwd=root, check=True)
        subprocess.run([str(root / 'state')], cwd=root, check=True)


if __name__ == '__main__':
    ap = argparse.ArgumentParser()
    ap.add_argument('--main', type=Path, required=True)
    ap.add_argument('--peach', type=Path, required=True)
    ap.add_argument('--cc', default='cc')
    args = ap.parse_args()
    check(args.main, args.peach, args.cc)
