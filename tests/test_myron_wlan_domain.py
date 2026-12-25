#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Exercise the staged domain header against a strict, host-only MMIO transcript."""
import argparse
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

TEST = r'''
#include <assert.h>
#include <errno.h>
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#define WIFI_TRY(call) do { int e_ = (call); if (e_) return e_; } while (0)
#define MYRON_WLAN_SID 0x1401u
#define MYRON_WLAN_CB_BASE 0x80000u
#define MYRON_WLAN_FAULT (2u << 16)
#define WIFI_IOVA 0x20000000ull
#define WIFI_DMA_BYTES 0x920000u
#define WIFI_DMA_LIMIT 0x30000000ull
#define WIFI_MSI_OFFSET 0x808000u

enum { W_CFG = 9, W_SMMU = 11, ArmSmmu4KSuccess = 0 };
typedef struct { unsigned slot; uint16_t sid; } ArmSmmu4KStream;
typedef struct { uint32_t id0; unsigned asid; } ArmSmmu4KContextConfig;
typedef struct {
    uint32_t tcr2, tcr, mair0, mair1, sctlr;
    uint64_t ttbr0, ttbr1;
} ArmSmmu4KContextImage;
static const ArmSmmu4KContextImage encoded = {
    0x12, 0x3480, 0x4488, 0x1177, 0x49, 0x00fe000156781000ull, 0
};
static ArmSmmu4KContextConfig wifi_context;
static unsigned wifi_bank, wifi_slot, myron_wlan_claimed;
static const uint64_t wifi_arena_first = 0x123400000ull, wifi_arena_last = 0x183d1f000ull, wifi_arena_msi = 0x203c08000ull;
static uint64_t wifi_context_offset;
static uint32_t wifi_context_control;
static int wifi_smmu_io, wifi_stream_result;
static size_t cb;
static ArmSmmu4KStream route;

enum Op { Encode, Recheck, Write32, Read32, Write64, Read64, Pci, Check };
struct Step { enum Op op; size_t offset; uint64_t value; };
static struct Step steps[80];
static unsigned count, at, fail_at, busy_at, busy_left, sid_write, release_write;
static unsigned tcr2, ctrl, fsr, pci, smr_check, responses[5], sid_writes, releases;

static void add(enum Op op, size_t offset, uint64_t value)
{
    assert(count < sizeof steps / sizeof steps[0]);
    steps[count++] = (struct Step){op, offset, value};
}
static void plan(unsigned bank, unsigned slot)
{
    assert((bank == 78 || bank == 79) && slot && slot < 128);
    wifi_bank = bank; wifi_slot = slot; myron_wlan_claimed = 1;
    wifi_context = (ArmSmmu4KContextConfig){0, 0xfe};
    route = (ArmSmmu4KStream){slot, 0x1401};
    cb = 0x80000u + bank * 4096u;
    count = 0;
    add(Encode, 0, 0);
    add(Recheck, 0, 0);
    tcr2 = count;
    const size_t offsets[] = {0x10, 0x30, 0x38, 0x3c, 0x20, 0x28};
    const uint64_t values[] = {0x12, 0x3480, 0x4488, 0x1177, 0x00fe000156781000ull, 0};
    for (unsigned i = 0; i < 6; ++i) {
        add(i < 4 ? Write32 : Write64, cb + offsets[i], values[i]);
        add(i < 4 ? Read32 : Read64, cb + offsets[i], values[i]);
    }
    add(Write32, cb + 0x610, 0xfe);
    add(Write32, cb + 0x7f0, 0xffffffffu);
    add(Read32, cb + 0x7f4, 0);
    add(Write32, cb, 9); // SCTLR.M on, fault interrupt off
    ctrl = count;
    add(Read32, cb, 9);
    // First, immediately below the arena, last, DMA ceiling, MSI.
    const uint64_t va[] = {0x20000000, 0x1ffff000, 0x2091f000, 0x30000000, 0x20808000};
    const uint64_t par[] = {0x123400040ull, 1, 0x183d1f040ull, 1, 0x203c08040ull};
    for (unsigned i = 0; i < 5; ++i) {
        add(Read32, cb + 0x8f0, 0);
        add(Write64, cb + 0x800, va[i]);
        add(Read32, cb + 0x8f0, 0);
        responses[i] = count;
        add(Read64, cb + 0x50, par[i]);
    }
    fsr = count; add(Read32, cb + 0x58, 0);
    pci = count; add(Pci, 4, 2);
    add(Check, 0, 0);
    smr_check = count; add(Read32, 0x800 + 4 * slot, 0);
    sid_write = count; add(Write32, 0x800 + 4 * slot, 0x80001401u);
    add(Read32, 0x800 + 4 * slot, 0x80001401u);
    add(Read32, 0xc00 + 4 * slot, 0x20000);
    release_write = count; add(Write32, 0xc00 + 4 * slot, bank);
    add(Read32, 0xc00 + 4 * slot, bank);
}

static int access_step(enum Op op, size_t off, uint64_t *v)
{
    // Exact address, access width and direction. GR1, other banks/slots,
    // unknown registers, reordered operations and extra accesses all fail.
    assert(at < count && steps[at].op == op && steps[at].offset == off);
    if (op == Write32 || op == Write64) assert(*v == steps[at].value);
    if (at == busy_at && busy_left) {
        assert(op == Read32);
        --busy_left; *v = 1; return 0;
    }
    unsigned index = at++;
    if (index == fail_at) return EIO;
    if (v) *v = steps[index].value;
    if (index == sid_write) ++sid_writes;
    if (index == release_write) ++releases;
    return 0;
}
static int wifi_rd(unsigned w, size_t off, uint32_t *v)
{
    assert(w == W_CFG || w == W_SMMU);
    uint64_t y = 0;
    int err = access_step(w == W_CFG ? Pci : Read32, off, &y);
    *v = (uint32_t)y;
    return err;
}
static int wifi_wr(unsigned w, size_t off, uint32_t v)
{
    assert(w == W_SMMU);
    uint64_t y = v;
    return access_step(Write32, off, &y);
}
static int wifi_access(unsigned w, size_t off, uint64_t *v, unsigned write, unsigned wide)
{
    assert(w == W_SMMU && wide == 1 && write <= 1);
    return access_step(write ? Write64 : Read64, off, v);
}
static int ArmSmmu4KEncodeContext(const ArmSmmu4KContextConfig *config, ArmSmmu4KContextImage *image)
{
    assert(config == &wifi_context && config->asid == 0xfe);
    *image = encoded;
    return access_step(Encode, 0, NULL);
}
static int myron_wlan_recheck(void) { return access_step(Recheck, 0, NULL); }
static int ArmSmmu4KCheckFaultedStreams(const int *io, const ArmSmmu4KStream *r,
                                      unsigned n, unsigned bank, int *result)
{
    assert(io == &wifi_smmu_io && result == &wifi_stream_result);
    assert(r == &route && n == 1 && r->sid == 0x1401 && r->slot == wifi_slot && bank == wifi_bank);
    return access_step(Check, 0, NULL);
}
#include "MyronWlanDomain.h"

static void run(int error, unsigned consumed, unsigned fail, unsigned busy, unsigned polls)
{
    fail_at = fail; busy_at = busy; busy_left = polls;
    at = sid_writes = releases = wifi_context_control = 0;
    wifi_context_offset = 0;
    assert(myron_wlan_bind(cb, &route) == error);
    if (at != consumed || busy_left) fprintf(stderr, "at=%u want=%u err=%d fail=%u busy=%u left=%u\n",at,consumed,error,fail,busy,busy_left);
    assert(at == consumed && !busy_left);
    assert(sid_writes == (consumed > sid_write && fail != sid_write));
    assert(releases == (consumed > release_write && fail != release_write));
    assert(wifi_context_offset == (error ? 0 : cb));
    assert(wifi_context_control == (error ? 0 : steps[ctrl].value));
}
static void bad_read(unsigned index, uint64_t value, int err)
{
    uint64_t saved = steps[index].value;
    steps[index].value = value;
    run(err, index == fsr ? pci + 1 : index + 1, count, count, 0);
    steps[index].value = saved;
}
int main(void)
{
    plan(78, 1);
    run(0, count, count, count, 0);
    plan(79, 127);
    run(0, count, count, count, 0);
    steps[tcr2 + 1].value |= 0x60; steps[ctrl].value |= 0x1000;
    run(0, count, count, count, 0);
    plan(78, 11);
    assert(myron_wlan_bind(cb, NULL) == ENOTSUP);
    assert(myron_wlan_bind(cb + 4096, &route) == ENOTSUP);
    assert(myron_wlan_bind(0x1000, &route) == ENOTSUP);
    myron_wlan_claimed = 0; run(ENOTSUP, 0, count, count, 0); myron_wlan_claimed = 1;
    route.sid++; run(ENOTSUP, 0, count, count, 0); route.sid--;
    route.slot++; run(ENOTSUP, 0, count, count, 0); route.slot--;
    wifi_context.asid = 0xff; run(ENOTSUP, 0, count, count, 0); wifi_context.asid = 0xfe;
    wifi_context.id0 = 1u << 26; run(ENOTSUP, 0, count, count, 0); wifi_context.id0 = 0;
    for (unsigned i = 0; i < count; ++i) {
        int err = steps[i].op == Encode ? ENOTSUP : steps[i].op == Check ? EBUSY : EIO;
        run(err, i + 1, i, count, 0);
        if (steps[i].op == Read32 &&
            (steps[i].offset == cb + 0x7f4 || steps[i].offset == cb + 0x8f0)) {
            run(0, count, count, i, 3);
            run(ETIMEDOUT, i, count, i, 10000);
        }
    }
    for (unsigned i = tcr2 + 1; i < tcr2 + 12; i += 2)
        bad_read(i, steps[i].value ^ 0x1000, ENOTSUP);
    bad_read(ctrl, 8, ENOTSUP);
    bad_read(ctrl, 0x49, ENOTSUP);
    for (unsigned i = 0; i < 5; ++i) {
        unsigned j = responses[i];
        if (i == 1 || i == 3) bad_read(j, wifi_arena_first, EACCES);
        else {
            bad_read(j, steps[j].value | 1, EFAULT);
            bad_read(j, steps[j].value ^ (1ull << 32), EFAULT);
            bad_read(j, steps[j].value ^ 4096, EFAULT);
        }
    }
    bad_read(fsr, 2, EIO); bad_read(fsr, 0x80000000u, EIO);
    bad_read(pci, 0, EIO); bad_read(pci, 6, EIO);
    bad_read(smr_check, 0x80000001u, EBUSY);
    bad_read(sid_write + 1, 0x80001402u, EIO);
    bad_read(release_write - 1, 0, EBUSY);
    bad_read(release_write + 1, MYRON_WLAN_FAULT, EIO);
    puts("PASS Myron WLAN domain: ordered mock MMIO, ATOS guards, timeouts and fault paths");
    return 0;
}
'''


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--domain', type=Path, required=True)
    parser.add_argument('--cc', default='cc')
    args = parser.parse_args()
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root/'MyronWlanDomain.h').write_bytes(args.domain.read_bytes())
        src = root/'domain.c'
        src.write_text(TEST)
        exe = root/'domain'
        subprocess.run([args.cc, '-std=c11', '-O2', '-Wall', '-Wextra', '-Werror',
                        str(src), '-o', str(exe)], check=True, timeout=60)
        subprocess.run([str(exe)], check=True, timeout=10)


if __name__ == '__main__':
    main()
