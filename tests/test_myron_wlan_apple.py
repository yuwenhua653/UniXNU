#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Compile the staged ioctl endpoint and worker handoff with kernel-call peers.

Pass the directory containing the patched Peach sources, after stage_peach().
The driver, events and wire layouts are production code. No device, radio,
firmware, recorded networks or user credentials enter this test.
"""
from pathlib import Path
import argparse
import subprocess
import tempfile

HEAD = r'''
#include <stdint.h>
#include <stdarg.h>
#include <stdio.h>
#include <string.h>
#include <assert.h>
#include <stdlib.h>
#include <errno.h>
#include <stddef.h>
#include "PeachNet.h"
#include "PeachApple80211.h"
#include "MyronWlanAssoc.h"
#ifdef __APPLE__
#include <sys/types.h>
#else
typedef uintptr_t user_addr_t;
#endif
_Static_assert(sizeof(user_addr_t) == sizeof(uintptr_t), "64-bit test host");
#define Z_WAITOK 0
#define Z_ZERO 0
#define kalloc_data(n,f) calloc(1,n)
#define kfree_data(p,n) free(p)
#define KEV_VENDOR_APPLE 1
#define KEV_IEEE80211_CLASS 6
static int net_lock, apple_lock;
static int *select_lock(unsigned channel) {
    assert(channel == 2 || channel == 3);
    return channel == 2 ? &net_lock : &apple_lock;
}
void myron_wlan_lock(unsigned channel) { int *m=select_lock(channel); assert(!*m); *m=1; }
void myron_wlan_unlock(unsigned channel) { int *m=select_lock(channel); assert(*m); *m=0; }
static uint64_t now;
static uint64_t mach_absolute_time(void) { return now*1000000u; }
static void absolutetime_to_nanoseconds(uint64_t t,uint64_t *ns){*ns=t;}
static int denied;
static void *current_proc(void){return NULL;}
static int proc_suser(void *p){(void)p; return denied;}
static int copyout(const void *p,user_addr_t u,size_t n){memcpy((void*)u,p,n);return 0;}
static int copyin(user_addr_t u,void *p,size_t n){memcpy(p,(void*)u,n);return 0;}
struct kev_msg {
    unsigned vendor_code, kev_class, kev_subclass, event_code;
    struct {void *data_ptr; unsigned data_length;} dv[5];
};
static int kev_post_msg(struct kev_msg *msg);
static void *net_interface = &now;
static unsigned ioctl_set_count, ioctl_get_count, rejected, drops, drop_next;
void myron_wlan_ioctl(unsigned setter, int type, int err) {
    assert(!net_lock && !apple_lock);
    if (setter) ++ioctl_set_count; else ++ioctl_get_count;
    if (setter && type==19 && err==EPERM) ++rejected;
}
void myron_wlan_event_error(void) { ++drops; }
'''

CHECK = r'''
static unsigned events[16], result, length;
static int kev_post_msg(struct kev_msg *msg) {
    assert(!net_lock && !apple_lock);
    assert(msg->vendor_code==1 && msg->kev_class==6 && msg->kev_subclass==1);
    assert(msg->dv[0].data_length==16 && !strcmp(msg->dv[0].data_ptr,"en0"));
    assert(msg->event_code<16);
    if (drop_next) { drop_next=0; return ENOBUFS; }
    ++events[msg->event_code];
    if(msg->event_code==9) {
        result=0; length=msg->dv[1].data_length;
        if(length) {
            assert(length==540);
            uint8_t *v=msg->dv[1].data_ptr;
            assert(v[0x218]==1); result=v[0x214];
            for(unsigned i=0;i<length;i++) if(i!=0x218 && i!=0x214)assert(!v[i]);
        } else assert(!msg->dv[1].data_ptr);
    }
    return 0;
}
void peach_net_link(unsigned up){net_online=up;peach_apple80211_link(up,0);}
static int io(unsigned command,int type,void *data,unsigned size) {
    AppleRequest r={.interface="en0",.type=type,.length=size,.data=(uintptr_t)data};
    return peach_apple80211_ioctl(command,&r);
}
#define GET(t,x) io(APPLE_GET,t,&(x),sizeof(x))
#define SET(t,x) io(APPLE_SET,t,&(x),sizeof(x))
static PeachWmi backend;
int main(void) {
    uint32_t power[6]={1,1,1}, reply[2],auth[4];
#ifdef MYRON_TEST_STORAGE
    assert(peach_net_init()==ENOMEM);
    have_snapshot=1;
#endif
    assert(!peach_net_init());
    assert(peach_net_init()==EALREADY);
    assert(SET(19,power)==ENXIO);
    backend.ready=1;
    peach_net_status(&backend,PeachNetReady,0);
    denied=EPERM;
    assert(SET(19,power)==EPERM);
    assert(rejected==1 && ioctl_set_count==2 && !ioctl_get_count);
    denied=0;
    drop_next=1;
    assert(!SET(19,power) && !GET(19,power) && power[2]==1);
    assert(ioctl_set_count==3 && ioctl_get_count==1 && drops==1);
    AppleScanRequest scan={.version=1};
    assert(!SET(10,scan)); assert(!SET(86,scan));
    PeachNetRequest req;
    assert(peach_net_take_request(&req) && req.action==PeachControlScan);
    assert(!peach_net_take_request(&req));
    backend.scan_finished=backend.scan_done=backend.bss_count=1;
    backend.bss[0].frequency=2412;
    backend.bss[0].ssid_bytes=1;
    backend.bss[0].ssid[0]=0x41;
    backend.bss[0].ie_bytes=4;
    memcpy(backend.bss[0].ies,"\060\002\001\000",4);
    peach_net_status(&backend,PeachNetReady,0);
    assert(events[10]==1);
    AppleScanResult bss={0};
    assert(!GET(11,bss) && bss.channel.channel==1 && bss.ssid_bytes==1 && bss.ie_bytes==4);
    assert(GET(11,bss)==EIO);
    assert(!GET(11,bss));
    union { AppleJoin656 modern; AppleJoin legacy; uint8_t bytes[656]; } wire={0};
    wire.modern.version=1; wire.modern.ssid_bytes=1; wire.modern.ssid[0]=0x41;
    assert(io(APPLE_SET,20,&wire,136)==EINVAL && io(APPLE_SET,20,&wire,655)==EINVAL);
    assert(!SET(20,wire));
    assert(peach_net_take_request(&req) && req.action==PeachControlJoin && req.assoc_bytes==656);
    assert(!myron_permit_data());
    assert(peach_net_selection(backend.bss,PeachStationOpen));
    peach_net_status(&backend,PeachNetHandshake,0);
    assert(!events[9] && GET(1,bss)==ENXIO);
    peach_net_status(&backend,PeachNetOnline,0);
    assert(events[9]==1 && length==540 && result==1 && myron_permit_data());
    assert(!GET(21,reply) && reply[1]==1);
    peach_net_status(&backend,PeachNetOnline,0);
    assert(events[9]==1);
    assert(!SET(22,reply));
    assert(peach_net_take_request(&req) && req.action==PeachControlLeave);
    peach_net_status(&backend,PeachNetReady,0);
    assert(!myron_permit_data());

    memset(&wire,0,sizeof(wire));
    wire.legacy.version=1; wire.legacy.ssid_bytes=1; wire.legacy.ssid[0]=0x41;
    assert(!io(APPLE_SET,20,&wire,592) && peach_net_take_request(&req));
    peach_net_status(&backend,PeachNetReady,ENOENT);
    assert(events[9]==2 && !length && !GET(21,reply) && reply[1]==2);
    assert(!GET(19,power) && power[2]);

    memset(&wire,0,sizeof(wire));
    wire.modern.version=1;wire.modern.ssid_bytes=1;wire.modern.ssid[0]=0x41;
    wire.modern.auth_upper=0x10;wire.modern.key_bytes=7;wire.modern.key_cipher=10;
    assert(SET(20,wire)==EOPNOTSUPP);
    wire.modern.key_bytes=8;memset(wire.modern.key,'!',8);
    assert(!SET(20,wire));
    assert(peach_net_take_request(&req) && req.join.security==PeachStationWpa2Psk);
    assert(peach_net_selection(backend.bss,PeachStationWpa2Psk));
    assert(!io(APPLE_GET,2,auth,12) && auth[2]==0x10 && !GET(2,auth));
    power[2]=0;
    assert(!SET(19,power) && events[9]==3 && result==2 && length==540);
    assert(!peach_net_selection(backend.bss,PeachStationWpa2Psk));
    assert(!GET(19,power) && !power[2]);
    assert(!myron_permit_data());
    assert(SET(10,scan)==ENETDOWN);
    peach_net_status(&backend,PeachNetOnline,0);
    assert(events[9]==3 && !net_online);
    assert(peach_net_take_request(&req) && req.action==PeachControlLeave);
    peach_net_status(&backend,PeachNetReady,0);
    power[2]=1;assert(!SET(19,power));
    assert(!SET(20,wire) && peach_net_take_request(&req));
    now=30000;
    assert(peach_net_take_request(&req) && req.action==PeachControlLeave);
    assert(events[9]==4 && result==9 && !myron_permit_data());
    peach_net_status(&backend,PeachNetOnline,0);
    assert(!net_online && events[9]==4);
    peach_net_status(&backend,PeachNetReady,0);
    assert(!SET(20,wire) && peach_net_take_request(&req));
    assert(peach_net_selection(backend.bss,PeachStationWpa2Psk));
    peach_net_status(&backend,PeachNetOnline,0);
    assert(events[9]==5 && result==1);
    // Same SSID and security, different request. A status from the previous
    // port can arrive before the worker takes this request.
    memset(wire.modern.key,'?',8);
    assert(!SET(20,wire) && events[9]==5 && !myron_permit_data());
    peach_net_status(&backend,PeachNetOnline,0);
    assert(events[9]==5 && !myron_permit_data());
    assert(peach_net_take_request(&req) && req.action==PeachControlJoin);
    assert(req.passphrase_bytes==8 && req.passphrase[0]=='?');
    assert(peach_net_selection(backend.bss,PeachStationWpa2Psk));
    peach_net_status(&backend,PeachNetHandshake,0);
    assert(events[9]==5 && !myron_permit_data());
    peach_net_status(&backend,PeachNetOnline,0);
    assert(events[9]==6 && result==1 && myron_permit_data());
    assert(!peach_net_take_request(&req));
    assert(!SET(29,reply) && !myron_permit_data());
    assert(peach_net_take_request(&req) && req.action==PeachControlLeave);
    peach_net_status(&backend,PeachNetReady,0);
    assert(!SET(20,wire));
    assert(!SET(22,reply) && events[9]==7 && result==2);
    assert(peach_net_take_request(&req) && req.action==PeachControlLeave);
    peach_net_status(&backend,PeachNetReady,0);
    assert(!SET(20,wire) && peach_net_take_request(&req));
    // A long target scan outlasted this request. Never start association.
    now+=30000;
    assert(!peach_net_selection(backend.bss,PeachStationWpa2Psk));
    assert(events[9]==8 && result==9 && !myron_permit_data());
    assert(peach_net_take_request(&req) && req.action==PeachControlLeave);
    peach_net_status(&backend,PeachNetReady,0);
    // A stale Online after dequeue still cannot authorize a new attempt.
    assert(!SET(20,wire) && peach_net_take_request(&req));
    peach_net_status(&backend,PeachNetOnline,0);
    assert(events[9]==9 && result==2 && !myron_permit_data());
    assert(peach_net_take_request(&req) && req.action==PeachControlLeave);
    peach_net_status(&backend,PeachNetReady,0);
    assert(!SET(20,wire) && peach_net_take_request(&req));
    peach_net_status(NULL,PeachNetFailed,EIO);
    assert(events[9]==10 && result==2 && !myron_permit_data());
    assert(!net_snapshot.count && !net_join_pending && !net_leave_pending);
    assert(GET(19,power)==ENXIO && SET(20,wire)==ENXIO);
    assert(!net_lock && !apple_lock);
    puts("PASS Myron 24A446: staged Apple80211, power, scan IEs, association events, cancellation, deadline, independent rejoin");
}
'''

STORAGE = r'''
#define MYRON_TEST_STORAGE
static unsigned have_snapshot;
PeachWmiBss (*myron_wlan_bss(void))[PEACH_WMI_BSS_ENTRIES] {
    static PeachWmiBss table[PEACH_WMI_BSS_ENTRIES];
    return have_snapshot ? &table : NULL;
}
'''

EVENT = r'''
#include <stdint.h>
#include <assert.h>
#include <errno.h>
#include <sys/types.h>
#define KEV_MSG_HEADER_SIZE 24
#define MCLBYTES 2048u
#define MLEN 224u
#define KEV_VENDOR_APPLE 1
#define KEV_IEEE80211_CLASS 6
#define os_atomic_inc(a,b) ((void)0)
#define m_get(a,b) 1
#define m_getcl(a,b,c) 2
struct event {
    uint32_t vendor_code,kev_class,kev_subclass,event_code;
    struct { uint32_t data_length; } dv[5];
};
static int choose(struct event *event_msg){
    int i,m;
    uint32_t total_size;
    ALLOC
    return m;
}
int main(void) {
    struct event e={1,6,1,9,{{16},{540}}};
    assert(choose(&e)==2);
    e.event_code=10; assert(choose(&e)==EMSGSIZE);
    e.event_code=9; e.kev_class=1; assert(choose(&e)==EMSGSIZE);
    e.kev_class=6; e.dv[1].data_length=548; assert(choose(&e)==EMSGSIZE);
    e.dv[1].data_length=UINT32_MAX; assert(choose(&e)==EMSGSIZE);
    e.dv[1].data_length=540; e.dv[2].data_length=1; assert(choose(&e)==EMSGSIZE);
    e.dv[1].data_length=0; assert(choose(&e)==1);
}
'''


def control_source(peach):
    apple = (peach / 'PeachApple80211.c').read_text()
    net = (peach / 'PeachNet.c').read_text()
    assert 'trace_frame(' not in net and 'pudding_fbcon_mark' not in apple
    assert 'bpf_attach(p, DLT_EN10MB, 14, NULL, NULL)' in net
    apple = apple[apple.index('#define APPLE_SET'):]
    net = net[net.index('#include "MyronWlanHost.h"'):net.index('static errno_t output(')]
    net = net[:net.index('static ifnet_t')] + net[net.index('static PeachControlStatusData'):]
    net = net[:net.index('static mbuf_t')] + 'static unsigned net_online;\n' + net[net.index('#include "MyronWlanQueue.h"'):]
    storage = STORAGE if '/* Myron scan storage */' in net else ''
    return HEAD + storage + net + apple


def check(peach, cc):
    with tempfile.TemporaryDirectory() as tmp:
        src = Path(tmp) / 'test.c'
        src.write_text(control_source(peach) + CHECK)
        exe = Path(tmp) / 'wlan'
        cmd = [cc, '-std=gnu11', '-O2', '-Wall', '-Wextra', '-Werror',
               '-fsanitize=undefined', '-fno-sanitize-recover=all',
               '-I', str(peach), '-I', str(peach.parents[1]), str(src), '-o', str(exe)]
        subprocess.run(cmd, check=True)
        subprocess.run([str(exe)], check=True)
        patch = (Path(__file__).resolve().parents[1] / 'myron-runtime/myron-wifi-event.patch').read_text()
        lines = [line[1:] for line in patch.splitlines() if line.startswith((' ', '+'))]
        block = '\n'.join(lines)
        src.write_text(EVENT.replace('ALLOC', block[block.index('const int assoc27'):block.index('if (m == 0)')]))
        subprocess.run(cmd, check=True)
        subprocess.run([str(exe)], check=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--peach', type=Path, required=True)
    parser.add_argument('--cc', default='cc')
    args = parser.parse_args()
    check(args.peach, args.cc)
