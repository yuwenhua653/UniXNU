#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Exercise real BSD packet queue and link transitions with synthetic mbufs."""
import argparse
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from test_myron_wlan_apple import control_source, CHECK

PEERS = r'''
typedef struct pkt {size_t len,off; unsigned char data[1518];} *mbuf_t;
typedef void *ifnet_t;
typedef int errno_t;
#define DLT_EN10MB 1
#define IFF_UP 1
#define IFF_RUNNING 64
#define MBUF_DONTWAIT 0
struct ifnet_stat_increment_param {unsigned packets_in,bytes_in;};
static unsigned alive, tx, rx, busy, inject, taps, reported;
static unsigned char frame[1518];
static int myron_permit_data(void);
static void queue_join(void){
    PeachNetRequest j={0};j.action=PeachControlJoin;j.assoc_bytes=656;
    j.join.version=PEACH_CONTROL_VERSION;j.join.ssid_bytes=1;j.join.ssid[0]='A';
    assert(!peach_net_request(&j) && !myron_permit_data());
}
static mbuf_t fake_packet(size_t size){
    mbuf_t p=calloc(1,sizeof(*p)); assert(p && size<=sizeof(p->data)); ++alive;
    p->len=size; memcpy(p->data,frame,size);return p;
}
static void mbuf_freem(mbuf_t m){assert(m && alive && !net_lock);--alive;free(m);}
#define mbuf_pkthdr_len(m) ((m)->len)
#define mbuf_getpacket(flags,m) (*(m)=fake_packet(0),0)
#define mbuf_setlen(m,n) ((m)->len=(n))
#define mbuf_pkthdr_setlen(m,n) assert((m)->len==(n))
#define mbuf_pkthdr_setrcvif(m,p) assert((p)==net_interface)
#define mbuf_pkthdr_setheader(m,h) assert((h)==(m)->data)
#define mbuf_data(m) ((m)->data)
#define mbuf_adj(m,n) ((m)->off+=(n),(m)->len-=(n))
#define ifnet_set_flags(p,v,mask) assert((p)==net_interface && (mask)==IFF_RUNNING && !net_lock)
#define ifnet_flags(p) ((p)==net_interface ? IFF_UP : 0)
#define link_event(up) assert(!net_lock && net_online==!!(up))
#define bpf_tap_out(p,kind,m,h,n) assert(!net_lock && (p)==net_interface && (m)->len>=14)
#define bpf_tap_in(p,kind,m,h,n) do {assert(!net_lock && (p)==net_interface && (h)==(m)->data && (n)==14);++taps;}while(0)
#define ifnet_stat_increment_out(p,pkts,bytes,errs) do {assert((p)==net_interface && !net_lock);reported+=(pkts);}while(0)
static int mbuf_copydata(mbuf_t m,int off,size_t size,void *data){
    assert(!net_lock && !off && m->len==size);
    memcpy(data,m->data,size);
    if(inject==3){inject=0;assert(!myron_net_power(0));}
    return 0;
}
static int mbuf_copyback(mbuf_t m,int off,size_t n,const void *data,int flags){
    assert(!net_lock && !off && !flags && n<=sizeof(m->data));memcpy(m->data,data,n);
    if(inject==2){inject=0;assert(!myron_net_power(0));}
    return 0;
}
int peach_tx_send(PeachTx *t,const void *data,size_t n,unsigned tid){
    assert(t->authorized && !tid && !net_lock && n==342 && !memcmp(data,frame,n));
    if(busy)return PeachCeFull;
    ++tx;
    if(inject==1){inject=0;assert(!myron_net_power(0));}
    if(inject==4){inject=0;queue_join();}
    return 0;
}
static int ifnet_input(ifnet_t p,mbuf_t m,struct ifnet_stat_increment_param *s){
    assert(!net_lock && p==net_interface && s->packets_in==1 && s->bytes_in==342);
    assert(m->off==14 && m->len==328 && !memcmp(m->data,frame,342));
    ++rx;mbuf_freem(m);return 0;
}
'''

TEST = r'''
static PeachWmi w;
static PeachTx t;
static void connect_peer(void){
    assert(!myron_net_power(1));PeachNetRequest j={0};queue_join();
    assert(peach_net_take_request(&j) && peach_net_selection(w.bss,0));
    peach_net_status(&w,PeachNetOnline,0);
    assert(myron_permit_data()); t.authorized=1;
}
static void drain(void){
    assert(!myron_permit_data());PeachNetRequest r;
    assert(peach_net_take_request(&r) && r.action==PeachControlLeave);
    peach_net_leave();t.authorized=0;
    peach_net_status(&w,PeachNetReady,0);
    assert(!net_pending && !net_count && !alive && !net_online && !net_lock);
}
int main(void){
    have_snapshot=1; w.ready=1;
    for(size_t i=0;i<sizeof(frame);++i)frame[i]=(unsigned char)i;
    assert(!peach_net_init());peach_net_status(&w,PeachNetReady,0);
    assert(output(net_interface,fake_packet(342))==ENETDOWN);
    peach_net_receive(frame,342);assert(!rx && !alive);
    connect_peer();
    assert(output(net_interface,fake_packet(13))==EMSGSIZE);
    peach_net_receive(frame,13);peach_net_receive(frame,1519);
    peach_net_receive(frame,342);assert(rx==1 && taps==1 && !alive);
    for(unsigned i=0;i<TX_QUEUE;++i)assert(!output(net_interface,fake_packet(342)));
    assert(output(net_interface,fake_packet(342))==ENOBUFS);
    busy=1;assert(!peach_net_transmit(&t) && net_pending && !tx && alive==TX_QUEUE);
    busy=0;assert(!peach_net_transmit(&t) && tx==16 && reported==tx && alive==TX_QUEUE-16);
    inject=1;assert(!peach_net_transmit(&t));
    assert(tx==17 && reported==tx && !myron_permit_data());drain();
    connect_peer();
    assert(!output(net_interface,fake_packet(342)));inject=3;
    assert(!peach_net_transmit(&t) && tx==17);drain();
    connect_peer();inject=2;
    peach_net_receive(frame,342);assert(rx==1 && taps==1);drain();
    connect_peer();
    PeachNetRequest scan={.action=PeachControlScan};
    assert(!peach_net_request(&scan) && peach_net_take_request(&scan));
    assert(myron_permit_data());
    assert(!output(net_interface,fake_packet(342)) && !peach_net_transmit(&t));
    assert(tx==18 && reported==tx && !alive && !net_lock && !apple_lock);
    peach_net_status(&w,PeachNetOnline,0);
    assert(events[10]==1);
    for(unsigned i=0;i<4;++i)assert(!output(net_interface,fake_packet(342)));
    inject=4;
    assert(!peach_net_transmit(&t) && tx==19 && !myron_permit_data());
    PeachNetRequest req;
    assert(peach_net_take_request(&req) && req.action==PeachControlJoin);
    peach_net_leave();assert(!alive && !net_pending && !net_count);
    assert(peach_net_selection(w.bss,0));peach_net_status(&w,PeachNetOnline,0);
    assert(myron_permit_data() && !peach_net_transmit(&t) && tx==19);
    assert(!myron_net_power(0));drain();
    puts("PASS en0: frame boundaries, queue pressure, busy retry, TX/RX cancellation, online scan and mid-batch rejoin");
}
'''


def check(peach, cc):
    net = (peach / 'PeachNet.c').read_text()
    queue = net[net.index('static mbuf_t'):net.index('#include "MyronWlanQueue.h"')]
    output = net[net.index('static errno_t output('):net.index('static errno_t interface_ioctl(')]
    link = net[net.index('static void set_link('):net.index('void peach_net_stop(')]
    control = control_source(peach).replace('static unsigned net_online;', '')
    idx = control.index('static PeachControlStatusData')
    control = control[:idx] + PEERS + net[net.index('#define TX_QUEUE'):net.index('#include "MyronWlanHost.h"')] + queue + control[idx:]
    with TemporaryDirectory() as root:
        path = Path(root) / 'frames.c'
        exe = path.with_suffix('')
        path.write_text(control + CHECK[:CHECK.index('void peach_net_link(')] + output + link + TEST)
        subprocess.run([cc, '-I', peach, '-I', peach.parents[1], '-std=gnu11', '-O2',
                        '-Wall', '-Wextra', '-Werror', '-fsanitize=address,undefined',
                        '-fno-sanitize-recover=all', path, '-o', exe], check=True)
        subprocess.run([exe], check=True, timeout=15, env=dict(os.environ, ASAN_OPTIONS='detect_leaks=0'))


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--peach', type=Path, required=True)
    parser.add_argument('--cc', default='cc')
    opts = parser.parse_args()
    check(opts.peach, opts.cc)
