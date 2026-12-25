#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Run the staged Myron command parser, register filter and route checks on host."""
import argparse
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory


HARNESS = r'''
#include <assert.h>
#include <errno.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#define PW_CMDDB_SIZE 0x20000u
#define PW_CMDDB_MAGIC 0x0c0330dbu
#define WIFI_TRY(expr) do { int e_ = (expr); if (e_) return e_; } while (0)
#define printf(...) ((void)0)
static uint8_t db[PW_CMDDB_SIZE];
static const uintptr_t pw_db_va = (uintptr_t)db;
static uint32_t pw_rd32(uintptr_t base, uint32_t off)
{
    uint32_t v;
    assert(base == pw_db_va && !(off & 3) && off <= sizeof(db)-4);
    memcpy(&v, db + off, sizeof(v));
    return v;
}
static uint16_t pw_db16(uint32_t off)
{
    assert(!(off & 1));
    return (uint16_t)(pw_rd32(pw_db_va, off & ~3u) >> (8u * (off & 3u)));
}
static void put16(unsigned i, uint16_t v) { memcpy(db+i,&v,2); }
static void put32(unsigned i, uint32_t v) { memcpy(db+i,&v,4); }
static void command_db(void)
{
    memset(db,0,sizeof(db));
    put32(4,PW_CMDDB_MAGIC);
    put16(8,3); put16(12,128); put16(14,1);
    put16(24,4); put16(26,64); put16(30,1);
    memcpy(db+144,"lmx.lvl",7);
    put32(160,0x30020); put16(164,10);
    put16(272,0); put16(274,48); put16(276,256); put16(278,384);
    memcpy(db+208,"L2G_E0",6);
    put32(224,0x40000);
}
enum { W_CFG, W_SMMU, W_NWIN };
static unsigned wifi_bank, wifi_slot, wifi_fault, reads, writes, touched;
static uint32_t regs[0x100000/4], cfg[2];
struct wifi_window { uint64_t pa; size_t bytes; uintptr_t va; };
static struct wifi_window wifi_windows[W_NWIN] = {
    {0, sizeof(cfg), (uintptr_t)cfg}, {0, sizeof(regs), (uintptr_t)regs}
};
static unsigned fuxi_gpu_access(uintptr_t va, uint64_t *value, unsigned write, unsigned wide)
{
    size_t width = wide ? 8 : 4;
    if (va >= (uintptr_t)regs && va < (uintptr_t)regs + sizeof(regs)) {
        size_t off = va - (uintptr_t)regs;
        unsigned page = off >> 12;
        assert(!page || page == 128 + 78 || page == 128 + 79);
        if (page) touched |= 1u << (page - 128 - 78);
    } else {
        assert(va >= (uintptr_t)cfg && va <= (uintptr_t)cfg + sizeof(cfg) - width);
    }
    if (write) { ++writes; memcpy((void *)va,value,width); }
    else { ++reads; *value = 0; memcpy(value,(const void *)va,width); }
    return 0;
}
'''

TESTS = r'''
static void check_db(void)
{
    uint32_t target = 0, level = 0;
    command_db();
    assert(!myron_vrm("L2G_E0",8,&target) && target == 0x40008);
    assert(!myron_arc("lmx.lvl",384,&target,&level) && target == 0x30020 && level == 3);
    assert(myron_arc("lmx.lvl",385,&target,&level) == ENOTSUP);
    assert(myron_vrm("lmx.lvl",4,&target) == EINVAL);
    assert(myron_vrm("L2G_E0",12,&target) == EINVAL);
    assert(myron_vrm("missing",0,&target) == ENOENT);
    assert(myron_vrm("123456789",0,&target) == EINVAL);
    put32(224,0x4fffc);
    assert(myron_vrm("L2G_E0",4,&target) == EINVAL);
    put32(224,0x50000);
    assert(myron_vrm("L2G_E0",4,&target) == EINVAL);
    command_db();
    put16(30,2); memcpy(db+232,db+208,24);
    assert(myron_vrm("L2G_E0",4,&target) == EINVAL);
    command_db(); put16(14,0xffff);
    assert(myron_arc("lmx.lvl",384,&target,&level) == EINVAL);
    command_db(); put16(164,3);
    assert(myron_arc("lmx.lvl",384,&target,&level) == EINVAL);
    command_db(); put16(12,0xffff); put16(166,0xffff);
    assert(myron_arc("lmx.lvl",384,&target,&level) == EINVAL);
    command_db(); put16(166,1);
    assert(myron_arc("lmx.lvl",384,&target,&level) == EINVAL);
    command_db(); put16(276,24);
    assert(myron_arc("lmx.lvl",384,&target,&level) == EINVAL);
    command_db(); put16(276,0);
    assert(myron_arc("lmx.lvl",384,&target,&level) == ENOTSUP);
    command_db(); put32(4,0);
    assert(myron_vrm("L2G_E0",8,&target) == EINVAL);
    assert(target == 0x30020 && level == 3);
}
#define REG(off) regs[(off)/4]
#define SMR(n) REG(0x800+4*(n))
#define ROUTE(n) REG(0xc00+4*(n))
#define CB(b,r) REG(MYRON_WLAN_CB_BASE+4096*(b)+(r))
static void reset(void)
{
    memset(regs,0,sizeof(regs)); reads = writes = touched = 0;
    myron_wlan_claimed = wifi_bank = wifi_slot = 0;
    cfg[0] = 0x110e17cbu; cfg[1] = 2;
    REG(0x20) = (1u<<30)|(1u<<27)|(15<<9)|16;
    REG(0x24) = 0x60000051u;
    REG(0x28) = 0x1555u;
    REG(0) = 0x002f0406;
    SMR(0) = 0x80000060; ROUTE(0) = 0;
    SMR(1) = 0x80000061; ROUTE(1) = 80;
    SMR(2) = 0x80000064; ROUTE(2) = 3;
    ROUTE(7) = MYRON_WLAN_FAULT;
    CB(78,0x58) = 0x400;
}
static void check_routes(void)
{
    reset();
    assert(!myron_wlan_preflight() && wifi_slot == 7 && wifi_bank == 78);
    assert(!myron_wlan_recheck() && touched == 1 && !writes);
    cfg[1] |= 4; assert(myron_wlan_recheck() == EBUSY);
    cfg[1] = 2; cfg[0] = 0; assert(myron_wlan_recheck() == EBUSY);
    cfg[0] = 0x110e17cb; SMR(7) = 0x80000050;
    assert(myron_wlan_recheck() == EBUSY && !writes);
    reset(); SMR(5) = 0x80011400;
    assert(myron_wlan_preflight() == EBUSY && !touched);
    reset(); SMR(5) = 0x80001401; ROUTE(5) = MYRON_WLAN_FAULT;
    assert(myron_wlan_preflight() == EBUSY && !touched);
    reset(); ROUTE(7) = 78;
    assert(!myron_wlan_preflight() && wifi_slot != 7 && wifi_bank == 79 && touched == 2);
    reset(); SMR(5) = 0x80000022; ROUTE(5) = 78; ROUTE(6) = 79;
    assert(myron_wlan_preflight() == EBUSY && !touched);
    reset(); CB(78,0) = 1; CB(79,0x20) = 1;
    assert(myron_wlan_preflight() == EBUSY && !writes);
    reset(); CB(78,0x58) |= 2; CB(79,0x28) = 0x800;
    assert(myron_wlan_preflight() == EBUSY && !writes);
    reset(); CB(78,4) = 0x40;
    assert(!myron_wlan_preflight() && wifi_bank == 79);
    CB(79,0) = 1; assert(myron_wlan_recheck() == EBUSY && !writes);
    reset(); REG(0x24) = 0x60000046;
    assert(myron_wlan_preflight() == ENOTSUP && !touched);
    reset(); REG(0x20) |= 1u<<8;
    assert(myron_wlan_preflight() == ENOTSUP && !touched);
    reset(); REG(0x20) |= 1u<<26;
    assert(myron_wlan_preflight() == ENOSYS && !touched && !writes);
    reset(); REG(0x20) |= 255u;
    assert(myron_wlan_preflight() == ENOTSUP && !touched);
    reset(); REG(0x48) = 1;
    assert(myron_wlan_preflight() == EBUSY && !touched);
    reset(); REG(0) = 0;
    assert(myron_wlan_preflight() == ENOTSUP && !touched);
    reset();
    for (unsigned i=1; i<16; ++i) ROUTE(i) = 1<<16;
    assert(myron_wlan_preflight() == EBUSY && !writes && !touched);
}
static void check_mmio(void)
{
    reset();
    uint32_t v;
    assert(!myron_wlan_preflight() && !myron_wlan_recheck());
    unsigned before = reads;
    assert(wifi_rd(W_SMMU,0x1000 + 4*78,&v) == ENOTSUP);
    assert(wifi_wr(W_SMMU,0x1800 + 4*78,1) == ENOTSUP);
    assert(wifi_wr(W_SMMU,0x800 + 4*7,0x80001401) == ENOTSUP);
    assert(wifi_wr(W_SMMU,MYRON_WLAN_CB_BASE + 4096*78,1) == ENOTSUP);
    myron_wlan_claimed = 1;
    assert(wifi_rd(W_SMMU,0x1800 + 4*78,&v) == ENOTSUP);
    assert(wifi_wr(W_SMMU,0x1000 + 4*78,1) == ENOTSUP);
    assert(wifi_rd(W_SMMU,MYRON_WLAN_CB_BASE,&v) == ENOTSUP);
    assert(wifi_rd(W_SMMU,MYRON_WLAN_CB_BASE + 4096*79,&v) == ENOTSUP);
    assert(wifi_wr(W_SMMU,0x48,1) == ENOTSUP);
    assert(wifi_wr(W_SMMU,0xc00,78) == ENOTSUP);
    assert(wifi_wr(W_SMMU,0xc00 + 4*7,79) == ENOTSUP);
    assert(wifi_wr(W_SMMU,0xc00 + 4*7,1<<16) == ENOTSUP);
    assert(wifi_wr(W_SMMU,0x800 + 4*7,0x80011400) == ENOTSUP);
    assert(reads == before && writes == 0);
    assert(!wifi_wr(W_SMMU,0xc00 + 4*7,78));
    assert(!wifi_wr(W_SMMU,0x800 + 4*7,0x80001401));
    assert(writes == 2 && ROUTE(7) == 78 && SMR(7) == 0x80001401);
    assert(!ROUTE(0) && SMR(0) == 0x80000060 && ROUTE(1) == 80);
}
int main(void)
{
    check_db();
    check_routes();
    check_mmio();
    puts("PASS Myron command ranges, route ownership, GR1 denial and register isolation");
    return 0;
}
'''


def check(main, cc):
    text = main.read_text()

    def block(start, end):
        pos = text.index(start)
        return text[pos:text.index(end, pos + len(start))]

    def section(name):
        return block('/* Myron ' + name + ' */', '/* End Myron ' + name + ' */')

    power = block('wifi_power(void)', 'wifi_phase = 1;')
    assert power.index('myron_wlan_preflight()') < power.index('myron_arc(') < power.index('wifi_pin(')
    dma = block('wifi_dma_locked(void)', 'wifi_phase = 4;')
    assert dma.index('myron_wlan_recheck()') < dma.index('myron_wlan_arena(') < dma.index('myron_wlan_claimed = 1;')
    assert dma.index('myron_wlan_claimed = 1;') < dma.index('ArmSmmu4KCheckFaultedStreams(')
    assert dma.rindex('myron_wlan_recheck()') > dma.index('ArmSmmu4KCheckFaultedStreams(')
    source = HARNESS + section('command DB validation') + section('apps SMMU access')
    source += block('static int\nwifi_access(', 'static int wifi_modify(')
    source += section('isolated WLAN route') + TESTS
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / 'limits.c').write_text(source)
        subprocess.run([cc, '-std=c11', '-Wall', '-Wextra', '-Werror', '-O2',
                        '-fsanitize=undefined', '-fno-sanitize-recover=all',
                        'limits.c', '-o', 'limits'], cwd=root, check=True)
        subprocess.run([str(root / 'limits')], cwd=root, check=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--main', required=True, type=Path)
    parser.add_argument('--cc', default='cc')
    args = parser.parse_args()
    check(args.main, args.cc)
