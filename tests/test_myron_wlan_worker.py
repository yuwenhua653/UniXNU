#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Exercise the staged worker, queue and ioctl implementation together.

Only transport and kernel services are peers. All connections are synthetic.
No firmware, device identifiers or user credentials are test inputs.
"""
import argparse
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from test_myron_wlan_apple import CHECK, control_source

PEERS = r'''
#include "PeachWlfw.h"
#include "PeachRsn.h"
// The restart budget comes from the actual staged host.
static unsigned wifi_net_attached, wifi_net_state, wifi_recoveries, wifi_phase;
static int wifi_fault, failures, ticks, stops, released, resets, attaches, retired, attempts, closed;
static int inject;
static PeachWmi wifi_wmi;
static PeachRsn wifi_rsn;
static PeachStation wifi_station;
static PeachWlfw wifi_wlfw;
static PeachHtc wifi_htc;
static PeachHtt wifi_htt;
static PeachTx wifi_tx;
static PeachNetRequest wifi_request;
typedef int wait_result_t;
static const char *wifi_step;
static void no_log(const char *fmt,...){(void)fmt;}
#define printf no_log
static void wifi_contain(void) { ++stops; }
void myron_wlan_firmware_release(void) { ++released; }
void myron_wlan_progress(unsigned p0,int e,unsigned s,unsigned b) {
    assert(p0==16);(void)b;
    if(e){assert(s==PeachNetFailed); ++failures;assert(e==(inject?ETIMEDOUT:EBUSY));}
}
static int current_thread(void){return 1;}
static void thread_terminate(int x){assert(x==1);++closed;}
static int wifi_start(void){
    wifi_phase=16;
    wifi_wmi.ready=1;wifi_wlfw.calibration_done=1;wifi_wlfw.calibration.bytes=&wifi_wlfw;
    return peach_wmi_passive_scan(&wifi_wmi);
}
int peach_net_attach(const unsigned char m[6]){assert(m==wifi_wmi.mac);++attaches;return 0;}
int peach_htc_poll(PeachHtc *h){(void)h;return 0;}
int peach_rsn_poll(PeachRsn *r){(void)r;return 0;}
void peach_rsn_clear(PeachRsn *r){(void)r;}
#define peach_rsn_pmk(...) abort_return()
#define peach_rsn_prepare(...) abort_return()
#define peach_rsn_start(...) abort_return()
static int abort_return(void){assert(0);return EINVAL;}
int peach_net_transmit(PeachTx *tx){assert(tx->authorized && myron_permit_data());return 0;}
static int wifi_firmware_recover(int err){(void)err;return abort_return();}
static int wifi_connection_recover(int err){(void)err;return abort_return();}
int peach_wmi_passive_scan(PeachWmi *w){
    w->scan_finished=w->scan_done=w->bss_count=1;
    w->bss[0].frequency=2412;w->bss[0].ssid_bytes=1;w->bss[0].ssid[0]='a';return 0;
}
int peach_wmi_passive_scan_target(PeachWmi *w,const unsigned char *s,unsigned n,const unsigned char *b){
    (void)w;(void)b;assert(n==1 && *s=='b');now+=30010;
    w->bss[0].ssid[0]='b';return 0;
}
int peach_station_candidate(const PeachWmiBss *b,unsigned security){(void)b;assert(!security);return 0;}
void peach_net_leave(void){net_online=0;}
int peach_station_recover_unkeyed(PeachStation *s){
    assert(!net_online && s->phase==PeachStationOpenAssociated);
    ++retired;wifi_tx.bound=0;wifi_tx.authorized=0;s->phase=PeachStationIdle;return 0;
}
int peach_station_associate(PeachStation *s,unsigned idx,unsigned security) {
    ++attempts;assert(!idx&&!security&&!wifi_tx.bound);wifi_tx.bound=1;
    s->phase=PeachStationOpenAssociated; s->security=PeachStationOpen; return 0;
}
int peach_wmi_authorize(PeachWmi *w,const PeachHtt *h){(void)w;(void)h;return 0;}
int peach_tx_authorize(PeachTx *t,unsigned n){assert(t->bound && n==1);t->authorized=n;return 0;}
static int wifi_restart_mission(PeachMhiDma cal){assert(cal.bytes==&wifi_wlfw);++resets;return ETIMEDOUT;}
// The polling boundary injects ioctl calls. No real time, network, or
// physical device is involved. Re-entry while a lock is held fails the test.
static void wifi_sleep(void *x,unsigned usec) {
    assert(!x);now+=usec/1000;
    AppleJoin656 a={.version=1,.ssid_bytes=1,.ssid={'a'}};
    unsigned char full[656]={0};memcpy(full,&a,sizeof(a));
    uint32_t power[6]={1,1,0};
    AppleScanRequest scan={.version=1};
    switch (++ticks) {
    case 1:
        assert(!SET(10,scan));
        break;
    case 2:
        assert(events[10]==1 && !SET(20,full));
        break;
    case 3:
        assert(myron_permit_data() && events[9]==1 && result==1);
        assert(!SET(20,full) && events[9]==1 && !myron_permit_data());
        break;
    case 4:
        assert(myron_permit_data() && events[9]==2 && retired==1 && !wifi_recoveries);
        assert(!SET(19,power));
        break;
    case 5:
        assert(!myron_permit_data() && retired==2);
        power[2]=1;
        assert(!SET(19,power));
        a.ssid[0]='b';
        memcpy(full,&a,sizeof(a));
        assert(!SET(20,full));
        break;
    case 6:
        assert(attempts==2 && events[9]==3 && result==9);
        break;
    case 7:
        assert(!SET(10,scan));
        break;
    case 8:
        assert(!SET(20,full));
        break;
    case 9:
        assert(myron_permit_data() && events[9]==4 && result==1);
        // Enter the protected-peer teardown path without a real key exchange.
        wifi_station.phase=PeachStationAwaitKeys;
        wifi_station.security=PeachStationWpa2Psk;
        wifi_recoveries=inject ? 0 : WIFI_RECOVERIES;
        assert(!SET(19,power));
        break;
    default:
        abort();
    }
}
'''
END = r'''
int main(int argc,char **argv){
    (void)argv;inject=argc>1;have_snapshot=1;
    myron_wlan_worker(NULL,0);
    assert(ticks==9 && stops==1 && closed==1 && attaches==1 && failures==1 && released==1);
    assert(resets==inject && !net_online && !myron_permit_data() && !net_leave_pending && !net_join_pending);
    assert(net_snapshot.state==PeachNetFailed && net_snapshot.count==0);
    assert(!net_lock&&!apple_lock);
    const unsigned char *cleared=(const unsigned char *)&wifi_request;
    for (size_t i=0;i<sizeof(wifi_request);++i) assert(!cleared[i]);
    puts(inject?"PASS worker through failed restart":"PASS worker through exhausted restart budget");
}
'''

def check(wlan, cc):
    peach = wlan / 'vendor/wcn7860'
    net = (peach / 'PeachNet.c').read_text()
    stop = net[net.index('void peach_net_stop('):]
    main = (wlan / 'myron_wifi.c').read_text()
    budget, = (line for line in main.splitlines() if line.startswith('#define WIFI_RECOVERIES '))
    request = main[main.index('static int wifi_restart_mission(PeachMhiDma calibration);'):
                   main.index('static int wifi_connection_recover(int error)')]
    worker = main[main.index('void\nmyron_wlan_worker('):]
    ioctl = CHECK[:CHECK.index('static PeachWmi backend;')]
    with TemporaryDirectory() as tmp:
        src = Path(tmp) / 'worker.c'
        exe = src.with_suffix('')
        src.write_text(control_source(peach) + stop + ioctl + budget + '\n' +
                       PEERS + request + worker + END)
        subprocess.run([cc, '-I', wlan, '-I', peach, '-O2', '-Wall', '-Wextra',
                        '-Werror', '-std=gnu11', '-fsanitize=address,undefined',
                        '-fno-sanitize-recover=all', src, '-o', exe], check=True)
        for args in ([], ['restart-fails']):
            subprocess.run([exe, *args], check=True, timeout=15,
                           env=dict(os.environ, ASAN_OPTIONS='detect_leaks=0'))


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--wlan', type=Path, required=True)
    parser.add_argument('--cc', default='cc')
    args = parser.parse_args()
    check(args.wlan, args.cc)
