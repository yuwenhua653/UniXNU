#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Parse the staged Myron WLAN translation unit against its real device headers.

The host supplies declarations for XNU-only services. Do not edit the generated
driver, remove function bodies or replace the vendor interfaces with stubs.
No assembly, linking, firmware, register accesses or radio traffic are involved.
"""
import argparse
from pathlib import Path
import shlex
import shutil
import subprocess
import tempfile

# Keep imports narrow. New OS dependencies must be reviewed instead of being
# accepted implicitly by a wildcard header generator.
KERNEL_HEADERS = {
    'sys/param.h', 'sys/systm.h', 'sys/random.h',
    'kern/clock.h', 'kern/locks.h', 'kern/thread.h', 'kern/sched_prim.h',
    'machine/machine_routines.h', 'pexpert/pexpert.h', 'pexpert/device_tree.h',
    'mach/vm_param.h',
}

PEER = r"""
#pragma once
#include <stdint.h>
#include <stddef.h>
#include <stdbool.h>
#include <stdarg.h>
#include <string.h>
#include <errno.h>

typedef int kern_return_t, wait_result_t, wait_interrupt_t;
typedef uintptr_t vm_offset_t;
typedef struct thread *thread_t;
typedef void (*thread_continue_t)(void *, wait_result_t);
typedef const void *DTEntry;
typedef void *event_t;
enum { NSEC_PER_USEC = 1000, THREAD_UNINT = 0, kSuccess = 1 };
#define THREAD_CONTINUE_NULL ((thread_continue_t)0)
#define PAGE_SIZE ((size_t)4096)
#define PAGE_MASK (PAGE_SIZE - 1u)
#define round_page(v) (((v) + PAGE_MASK) & ~PAGE_MASK)

void read_random(void *, unsigned);
void clock_interval_to_deadline(uint32_t, uint32_t, uint64_t *);
void absolutetime_to_nanoseconds(uint64_t, uint64_t *);
uint64_t mach_absolute_time(void);
void delay(int);
thread_t current_thread(void);
wait_result_t assert_wait_deadline(event_t, wait_interrupt_t, uint64_t);
wait_result_t thread_block(thread_continue_t);
kern_return_t thread_terminate(thread_t);
int SecureDTLookupEntry(DTEntry, const char *, DTEntry *);
int SecureDTGetProperty(DTEntry, const char *, const void **, unsigned *);
"""


def check(main, smmu, cc):
    main = main.resolve(strict=True)
    smmu = smmu.resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix='myron-wlan-host-') as temp:
        root = Path(temp)
        (root / 'xnu_peer.h').write_text(PEER)
        for name in KERNEL_HEADERS:
            path = root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text('#include <xnu_peer.h>\n')
        # Resolve the same public ArmSmmu4K headers for both flattened and
        # upstream vendor layouts, without shadowing local board/vendor files.
        include = root / 'vendor/adreno'
        include.mkdir(parents=True)
        for h in smmu.glob('ArmSmmu4K*.h'):
            shutil.copyfile(h, include / h.name)
        deps = root / 'driver.d'
        subprocess.run([cc, '-std=c11', '-fsyntax-only', '-Wall', '-Wextra',
                        '-Werror=implicit-function-declaration', '-Werror=implicit-int',
                        '-Werror=incompatible-pointer-types', '-Werror=int-conversion',
                        '-Werror=return-type', '-I', root, '-I', main.parent,
                        '-I', include, '-MMD', '-MF', deps, '-MT', 'driver',
                        main], check=True)
        # A source excluded by feature guards must not turn this into a
        # successful empty translation unit.
        included = {Path(x).name for x in shlex.split(deps.read_text().replace('\\\n', ' '))[1:]}
        required = {'MyronWlanHost.h', 'ArmSmmu4KStreams.h', 'PeachMhiFirmware.h',
                    'PeachMhiHost.h', 'PeachWlfw.h', 'PeachWmi.h', 'PeachNet.h'}
        if required - included:
            raise ValueError('missing staged WLAN headers: ' + ', '.join(sorted(required - included)))
        print('PASS: staged Myron WLAN C11 driver, real WCN7860 and ArmSmmu4K headers; syntax only')


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--main', type=Path, required=True)
    p.add_argument('--smmu', type=Path, required=True)
    p.add_argument('--cc', default='cc')
    args = p.parse_args()
    check(args.main, args.smmu, args.cc)
