#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Run the production disconnect path with deterministic transport callbacks."""
import argparse
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

HEAD = r'''
#include <assert.h>
#include <errno.h>
#include <stdio.h>
#include <string.h>
#include "PeachNet.h"
#include "PeachRsn.h"
#include "PeachWlfw.h"
static PeachStation wifi_station;
static PeachTx wifi_tx;
static PeachRsn wifi_rsn;
static PeachWmi wifi_wmi;
static PeachWlfw wifi_wlfw;
static int wifi_fault;
static unsigned wifi_net_state, wifi_recoveries, clear, leave, reset, retire, fault;
enum { OK, RETIRE_DENIED, STILL_BOUND, RESTART_FAILED, ADDRESS_CHANGED, NO_READY };
void peach_net_leave(void) { assert(wifi_net_state==PeachNetRecovering); ++leave; }
void peach_rsn_clear(PeachRsn *r) { assert(r==&wifi_rsn && leave==1); ++clear; }
int peach_station_recover_unkeyed(PeachStation *s) {
    assert(s==&wifi_station && s->security==PeachStationOpen && clear==1);
    ++retire;
    if (fault==RETIRE_DENIED) return EBUSY;
    s->phase=PeachStationIdle;
    wifi_tx.authorized=0;
    wifi_tx.bound=fault==STILL_BOUND;
    return 0;
}
static int wifi_restart_mission(PeachMhiDma calibration) {
    assert(calibration.bytes==&wifi_wlfw && leave==1 && clear==1);
    ++reset;
    wifi_station.phase=PeachStationIdle;
    wifi_tx.bound=wifi_tx.authorized=0;
    if (fault==RESTART_FAILED) return ETIMEDOUT;
    if (fault==ADDRESS_CHANGED) ++wifi_wmi.mac[5];
    wifi_wmi.ready=fault!=NO_READY;
    return 0;
}
'''

TEST = r'''
static void scenario(unsigned open, unsigned used, unsigned inject,
                     unsigned expected_resets, int error) {
    clear=leave=reset=retire=0;
    fault=inject;
    wifi_recoveries=used;
    wifi_net_state=PeachNetOnline;
    wifi_wlfw.calibration.bytes=&wifi_wlfw;
    wifi_wlfw.calibration_done=1;
    wifi_station.security=open ? PeachStationOpen : PeachStationWpa2Psk;
    wifi_station.phase=open ? PeachStationOpenAssociated : PeachStationAwaitKeys;
    wifi_wmi.ready=wifi_tx.bound=wifi_tx.authorized=1;
    assert(myron_retire_connection()==error);
    assert(clear==1 && leave==1 && retire==(open && !wifi_fault));
    assert(reset==expected_resets && wifi_recoveries==used+expected_resets);
    assert(wifi_net_state==(error ? PeachNetRecovering : PeachNetReady));
    if (!error) assert(!wifi_tx.bound && !wifi_tx.authorized);
}
int main(void) {
    scenario(1,3,OK,0,0);
    scenario(1,0,RETIRE_DENIED,1,0);
    scenario(1,1,STILL_BOUND,1,0);
    scenario(0,2,OK,1,0);
    scenario(0,3,OK,0,EBUSY);
    scenario(1,3,RETIRE_DENIED,0,EBUSY);
    scenario(0,0,RESTART_FAILED,1,ETIMEDOUT);
    scenario(0,0,ADDRESS_CHANGED,1,EIO);
    scenario(0,0,NO_READY,1,EIO);
    wifi_fault=1;
    scenario(1,0,OK,0,EIO);
    puts("PASS Myron unkeyed retirement, restart budget, failed restart and endpoint checks");
}
'''


def check(main, cc):
    source = main.read_text()
    helper = source[source.index('static int myron_retire_connection(void)'):
                    source.index('static int wifi_connection_request(void)')]
    budget, = (line for line in source.splitlines() if line.startswith('#define WIFI_RECOVERIES '))
    assert 'err = myron_retire_connection();' in source
    assert 'wifi_net_state = PeachNetFailed;\n            goto clear_request;' in source
    worker = source[source.index('void\nmyron_wlan_worker('):]
    assert worker.index('wifi_net_state == PeachNetFailed) break;') < worker.index('wifi_connection_recover(err)')
    assert worker.index('peach_net_stop(err);') < worker.index('wifi_contain();')
    assert 'myron_wlan_progress(wifi_phase, err, PeachNetFailed, 0)' in worker
    for phase in range(104, 111):
        assert source.count(f'myron_wlan_progress({phase}, 0, wifi_net_state, 0);') == 1
    with TemporaryDirectory() as tmp:
        src = Path(tmp) / 'retire.c'
        src.write_text(HEAD + budget + '\n' + helper + TEST)
        out = src.with_suffix('')
        subprocess.run([cc, '-Wall', '-Wextra', '-Werror', '-std=c11', '-O2',
                        '-fsanitize=undefined', '-fno-sanitize-recover=all',
                        '-I', main.parent/'vendor/wcn7860', src, '-o', out], check=True)
        subprocess.run([out], check=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--main', type=Path, required=True)
    parser.add_argument('--cc', default='cc')
    args = parser.parse_args()
    check(args.main, args.cc)
