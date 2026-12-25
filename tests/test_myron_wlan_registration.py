#!/usr/bin/env python3
"""Exercise the unchanged WLAN preparation/cleanup bodies with fake IOKit peers."""
import argparse
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

PEER = r'''
#include <cassert>
#include <cerrno>
#include <cstring>
#include <cstdint>
#include <cstdio>
using wait_result_t=int;
enum { KERN_SUCCESS=0 };
enum Fault { Success, Fw, ThirdLock, Network, RefuseLoad, Collision, MetaFail, State, Gpu };
static Fault fault;
static bool loading, conflict, started;
static unsigned post, init, state, releases, sleeps, nlocks;
static int result;
static volatile uint32_t myron_gpu_complete;
static uint64_t wlanSample;
struct { const char *name; } g_kernel_kmod_info = {"kernel"};
struct IOLock {};
static IOLock *locks[4];
static IOLock *IOLockAlloc(){
    if(fault==ThirdLock&&nlocks==2)return nullptr;
    ++nlocks;
    return new IOLock;
}
static void IOLockFree(IOLock *p){assert(nlocks&&p);--nlocks;delete p;}
static void IOSleep(unsigned){++sleeps;}
static void myron_wlan_progress(unsigned phase,int e,unsigned,unsigned){wlanSample=phase;result=e;}
static int myron_wlan_firmware_init(){return fault==Fw?EACCES:0;}
static void myron_wlan_firmware_release(){++releases;}
static int myron_wlan_state_init(){++state;return fault==State?ENOMEM:0;}
static int OSKextLoadKextWithIdentifier(const char *s){
    assert(!loading&&!strcmp(s,"com.apple.iokit.IONetworkingFamily"));
    return fault==Network?1:0;
}
struct OSSymbol {
    const char *s;
    static const OSSymbol *withCString(const char *s){return new OSSymbol{s};}
    void release() const {delete this;}
};
struct OSMetaClass {
    static const OSMetaClass *getMetaClassWithName(const OSSymbol *s){
        static OSMetaClass instance;
        return conflict&&!strcmp(s->s,"IO80211Interface")?&instance:nullptr;
    }
    static void *preModLoad(const char *k){
        assert(!loading&&!strcmp(k,"kernel"));
        if(fault==RefuseLoad)return nullptr;
        // A competing registration finishes while the WLAN thread waits.
        if(fault==Collision)conflict=true;
        loading=true;
        return &loading;
    }
    static int postModLoad(void *h){
        assert(loading&&h==&loading);
        ++post;loading=false;
        return fault==MetaFail?1:0;
    }
};
static void myron_wlan_classes(){
    assert(loading&&!conflict&&!init);++init;
}
static int current_thread(){return 1;}
static void thread_terminate(int t){assert(t==1);}
static void myron_wlan_worker(void *,int){assert(!loading&&init&&state&&nlocks==4);started=true;}
'''
TEST = r'''
static void run(Fault issue,int expected,unsigned ran,unsigned closed){
    loading=conflict=started=false;
    post=init=state=releases=sleeps=0;
    assert(!nlocks);
    fault=issue;
    myron_gpu_complete=issue!=Gpu;
    bringup(nullptr,0);
    assert(result==expected&&post==closed&&init==ran&&!loading);
    assert(wlanSample==(issue==Gpu?100u:issue==Fw?101u:102u));
    if(issue==Success){
        assert(started&&state==1&&!releases&&nlocks==4);
        for(IOLock *&l:locks){IOLockFree(l);l=nullptr;}
    }else{
        assert(!started&&releases==1&&!nlocks);
        for(auto l:locks)assert(!l);
        assert(state==(issue==State?1u:0u));
    }
}
int main(){
    run(Gpu,ETIMEDOUT,0,0);
    run(Fw,EACCES,0,0);
    run(ThirdLock,ENOMEM,0,0);
    run(Network,ENODEV,0,0);
    run(RefuseLoad,EBUSY,0,0);
    run(Collision,EEXIST,0,1);
    run(MetaFail,ENODEV,1,1);
    run(State,ENOMEM,1,1);
    run(Success,0,1,1);
    puts("PASS: worker startup, late registration race, failure cleanup");
}
'''

def run(path,cxx):
    src=path.read_text()
    lookup=src[src.index("static bool registered("):src.index("\n}\n}",src.index("static bool registered("))+2]
    setup=src[src.index("static int prepareRadio("):src.index('extern "C" void myron_wlan_start(')]
    with TemporaryDirectory() as t:
        code=Path(t)/"registration.cpp"
        code.write_text(PEER+lookup+"\n"+setup+TEST)
        binary=code.with_suffix('')
        subprocess.run([cxx,'-std=c++17','-Wall','-Wextra','-Werror','-fno-exceptions',
                        '-fsanitize=address,undefined','-fno-sanitize-recover=all',code,'-o',binary],check=True)
        subprocess.run([binary],check=True,env=dict(os.environ,ASAN_OPTIONS='detect_leaks=0'))

if __name__=='__main__':
    p=argparse.ArgumentParser()
    p.add_argument('--src',type=Path,default=Path(__file__).resolve().parents[1]/'myron-runtime/MyronWlanHost.cpp')
    p.add_argument('--cxx',default='c++')
    args=p.parse_args()
    run(args.src,args.cxx)
