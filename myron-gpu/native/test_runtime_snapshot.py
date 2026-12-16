#!/usr/bin/env python3
"""Compile the live provider with the pinned backend's real diagnostic fields."""
import argparse
from pathlib import Path
import subprocess
import tempfile
p=argparse.ArgumentParser();p.add_argument('--references',type=Path,required=True);p.add_argument('--cxx',default='c++');a=p.parse_args()
here=Path(__file__).resolve().parent
from prepare_sources import stage
with tempfile.TemporaryDirectory() as tmp:
    stage(a.references,Path(tmp)/'source')
    driver=Path(tmp)/'source/NativeAdreno'
    source=(driver/'NativeAdrenoPublish.cpp').read_text()
    core=(driver/'NativeAdrenoUserClient.cpp').read_text()
    assert 'queue_base_+static_cast<uint32_t>(request->queue)' in core
    assert 'if(window_bytes_){reply->va_start=window_start_;reply->va_size=window_bytes_;}' in core
    assert 'if(slot<6)' in core and 'native_adreno_window_overflow[6][3]' in core
    assert 'slot*NativeAdrenoAbiMaxQueues,kClientWindows[slot].start,kClientWindows[slot].bytes' in source
    counters=core[core.index('extern "C" {volatile uint32_t native_adreno_client_stats'):core.index('static void noteLive(')]
    windows=source[source.index('// Myron client windows:'):source.index('// End Myron client windows')]
    assert 'GpuApertureBytes=0x80000000' in (driver/'NativeAdrenoGpuContext.h').read_text()
start=source.index('struct NativeAdrenoMetalDiag {')
diag=source[start:source.index('} native_adreno_metal_diag;',start)+len('} native_adreno_metal_diag;')]
start=source.index('struct NativeAdrenoClientRecord {')
records=source[start:source.index('/* Why the latest mount',start)]
helpers=source[source.index('// Renderer accounting'):source.index('// End renderer accounting')]
stream=source[source.index('/* Myron per-process stream */'):source.index('/* End Myron per-process stream */')]
fixture='''#include <cstdint>
#include <cassert>
#include <cstring>
'''+windows+'''
enum : unsigned {NativeAdrenoAbiMaxQueues=8};
'''+counters+'''
bool busy=false,locked=false;
struct Ring {uint32_t lastSubmitted(){assert(locked);return 9;} uint32_t completedFence(){assert(locked);return 8;} bool poisoned(){return true;}} ring;
const char *user="backboardd";
enum {kIOReturnUnsupported=1};
void copyText(char *p,const char *s,size_t n){assert(n);size_t k=strlen(s);if(k>=n)k=n-1;memcpy(p,s,k);p[k]=0;}
void proc_selfname(char *p,size_t n){copyText(p,user,n);}
#define strlcpy copyText
uint64_t stamp=10000;
struct {struct Clock {void *cookie=nullptr;uint64_t (*now_us)(void*)=[](void*){return stamp;};} clock;
 void *lock=(void*)1;Ring *ring=&::ring;bool kernel_client=false,slots[NativeAdrenoMaxClients]={};} g;
unsigned sleeps;bool free_one;
void IOLockLock(void*){assert(!locked);locked=true;}
void IOSleep(unsigned n){assert(n==2 && !locked);++sleeps;if(free_one)g.slots[2]=false;}
bool IOLockTryLock(void*){if(busy)return false;locked=true;return true;}
void IOLockUnlock(void*){assert(locked);locked=false;}
'''+diag+records+helpers+'''
extern "C" {
volatile uint32_t myron_gpu_overflow_stats[4];
volatile uint32_t native_adreno_pool_stats[8],native_adreno_method_stats[20][4];
volatile uint64_t native_adreno_wait_outer[4];
}
#include "MyronGpuRuntimeProvider.h"
int emit(unsigned value){
'''+stream+'''
 return kIOReturnUnsupported;
}
#undef strlcpy
int main(){
 MyronGpuRuntime out{};myron_gpu_runtime(nullptr);
 native_adreno_metal_diag.opens=7;native_adreno_metal_diag.calls=99;
 assert(NativeAdrenoMaxClients==6 && myron_windows_valid());
 assert(kClientWindows[0].start==0x20000000 && kClientWindows[0].bytes==0x40000000);
 assert(kClientWindows[4].start==0x0A000000 && kClientWindows[5].start==0x15000000);
 assert(kClientWindows[4].bytes==(176u<<20) && kClientWindows[5].bytes==(176u<<20));
 for(unsigned i=0;i<NativeAdrenoMaxClients;++i)
   clientStats(i*NativeAdrenoAbiMaxQueues,kClientWindows[i].bytes)[2]=7+i;
 clientStats(0,0)[2]=17;
 native_adreno_pool_stats[3]=200;
 native_adreno_method_stats[19][1]=7;native_adreno_wait_outer[3]=UINT64_C(12345678901);
 myron_gpu_overflow_stats[0]=4096;strcpy(native_adreno_client_log[7].name,"PosterBoard");
 myron_gpu_short_polls[0]=22;myron_gpu_short_polls[1]=11;
 myron_gpu_view_log[7]={10,9,8,1,9,4096,1,888,2,1};myron_gpu_failure_ms[3]=890;
 strcpy(native_adreno_client_text[3].text,"allocation refused");
 myron_gpu_runtime(&out);assert(out.available&&out.opens==7&&out.calls==99&&out.submitted==9&&out.retired==8&&out.poisoned&&!locked);
 assert(out.pool[3]==200&&out.clients[4][2]==11&&out.clients[5][2]==12&&out.clients[6][2]==17&&out.methods[19][1]==7&&out.waits[3]==UINT64_C(12345678901));
 assert(out.overflow[0]==4096&&!strcmp(out.owners[7].name,"PosterBoard")&&!strcmp(out.failures[3].text,"allocation refused"));
 assert(out.short_polls[0]==22&&out.short_polls[1]==11);
 assert(out.views[7].query==2&&out.views[7].info==1);
 assert(out.views[7].cpu==10&&out.views[7].created==9&&out.views[7].reused==8&&out.views[7].failed==1);
 assert(out.views[7].bytes==4096&&out.views[7].ms==888&&out.failure_ms[3]==890);
 // All general rows occupied: renderers retain distinct records, and
 // spare diagnostic rows never change hardware capacity.
 IOLockLock(g.lock);
 for(unsigned i=0;i<7;++i)native_adreno_client_log[i].name[0]='0'+i;
 assert(!clientRecord("Unrelated") && myron_renderer("AegirPosterX")==-1);
 const char *names[]={"MercuryPosterExtens","AegirPoster","CollectionsPoster",
                     "GradientPosterExten","PhotosPosterProvide","SBRendererService"};
 for(unsigned i=0;i<6;++i)assert(clientRecord(names[i])==&native_adreno_client_log[8+i]);
 assert(myron_pick_slot(true,"kernel", -1)==0 && myron_pick_slot(false,"backboardd",-1)==0);
 assert(myron_pick_slot(false,names[0],0)==1 && !sleeps);
 g.slots[1]=g.slots[2]=g.slots[3]=true;
 assert(myron_pick_slot(false,names[1],1)==4 && !sleeps);
 g.slots[4]=true;
 assert(myron_pick_slot(false,"WidgetRenderer_Defa",-1)==5 && !sleeps);
 g.slots[5]=true;
 assert(myron_pick_slot(false,"Other",-1)==6 && !sleeps);
 assert(myron_pick_slot(false,names[0],0)==6 && sleeps==1 && locked);
 free_one=true;
 assert(myron_pick_slot(false,names[1],1)==2 && sleeps==2 && locked);
 clientRecord(names[0])->refused=300;clientRecord(names[1])->opens=2;
 myron_gpu_view_log[9].info=1;myron_gpu_view_log[9].cpu=1000;
 myron_mounts[5].scope=3;myron_mounts[5].core=1;
 IOLockUnlock(g.lock);
 myron_gpu_runtime(&out);
 assert(out.renderers[0].refused==255 && out.renderers[0].full==1 && out.renderers[0].retry==1);
 assert(out.renderers[1].retry==1 && !out.renderers[1].full && out.renderers[1].opens==2);
 assert(out.renderers[1].info==1 && out.renderers[1].cpu==255 && !out.renderers[0].info);
 assert(out.renderers[5].scope==3 && out.renderers[5].core==1);
 user="iconservicesagent";emit(0x7fff);emit(0x7041);
 stamp=22000;user="chronod";emit(0x7fff);emit(0x7042);
 user="iconservicesagent";emit(0x7043);
 user="backboardd";emit(0x7fff);emit(0x7053);
 user="chronod";emit(0x7044);
 myron_gpu_runtime(&out);
 assert(!strcmp(out.failures[0].text,"AC") && out.failure_ms[0]==10);
 assert(!strcmp(out.failures[1].text,"BD") && out.failure_ms[1]==22);
 assert(!strcmp(native_adreno_metal_diag.report2,"S"));
 emit(0x7ffe);emit(0x7045);assert(!strcmp(native_adreno_metal_diag.report,"E"));
 user="iconservicesagent";for(unsigned i=0;i<80;++i)emit(0x7046);
 assert(strlen(native_adreno_client_text[0].text)==63);
 myron_report_busy=1;myron_gpu_runtime(&out);
 assert(out.available && !out.failures[0].name[0] && !out.failure_ms[0]);
 emit(0x7fff);assert(myron_report_busy==1 && strlen(native_adreno_client_text[0].text)==63);
 myron_report_busy=0;
 busy=true;myron_gpu_runtime(&out);assert(!out.available&&!out.opens&&!out.submitted&&!locked);
 assert(!out.views[7].query&&!out.views[7].info);
 assert(!out.views[7].cpu&&!out.failure_ms[3]&&!out.renderers[0].retry);
 assert(!out.pool[3]&&!out.clients[4][2]&&!out.methods[19][1]&&!out.waits[3]);
 busy=false;g.ring=nullptr;myron_gpu_runtime(&out);assert(out.available&&!out.submitted&&!locked);
 g.lock=nullptr;myron_gpu_runtime(&out);assert(!out.available);
}
'''
with tempfile.TemporaryDirectory() as tmp:
 src=Path(tmp)/'test.cpp';exe=Path(tmp)/'test';src.write_text(fixture)
 subprocess.run([a.cxx,'-std=c++17','-Wall','-Wextra','-Werror','-fsanitize=undefined','-I',here,src,'-o',exe],check=True)
 subprocess.run([exe],check=True)
print('PASS live GPU provider: pinned fields, busy/null refusal, ring counters under lock, no MMIO')
