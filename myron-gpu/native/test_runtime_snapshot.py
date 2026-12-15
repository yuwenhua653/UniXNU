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
    source=(Path(tmp)/'source/NativeAdreno/NativeAdrenoPublish.cpp').read_text()
start=source.index('struct NativeAdrenoMetalDiag {')
diag=source[start:source.index('} native_adreno_metal_diag;',start)+len('} native_adreno_metal_diag;')]
start=source.index('struct NativeAdrenoClientRecord {')
records=source[start:source.index('/* Why the latest mount',start)]
stream=source[source.index('/* Myron per-process stream */'):source.index('/* End Myron per-process stream */')]
fixture='''#include <cstdint>
#include <cassert>
#include <cstring>
bool busy=false,locked=false;
struct Ring {uint32_t lastSubmitted(){assert(locked);return 9;} uint32_t completedFence(){assert(locked);return 8;} bool poisoned(){return true;}} ring;
const char *user="backboardd";
enum {kIOReturnUnsupported=1};
void copyText(char *p,const char *s,size_t n){assert(strlen(s)<n);memcpy(p,s,strlen(s)+1);}
void proc_selfname(char *p,size_t n){copyText(p,user,n);}
#define strlcpy copyText
uint64_t stamp=10000;
struct {struct Clock {void *cookie=nullptr;uint64_t (*now_us)(void*)=[](void*){return stamp;};} clock;
 void *lock=(void*)1;Ring *ring=&::ring;} g;
bool IOLockTryLock(void*){if(busy)return false;locked=true;return true;}
void IOLockUnlock(void*){assert(locked);locked=false;}
'''+diag+records+'''
extern "C" {
volatile uint32_t myron_gpu_overflow_stats[4];
volatile uint32_t native_adreno_pool_stats[8],native_adreno_client_stats[5][6],native_adreno_method_stats[20][4];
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
 native_adreno_pool_stats[3]=200;native_adreno_client_stats[4][2]=11;
 native_adreno_method_stats[19][1]=7;native_adreno_wait_outer[3]=UINT64_C(12345678901);
 myron_gpu_overflow_stats[0]=4096;strcpy(native_adreno_client_log[7].name,"PosterBoard");
 myron_gpu_short_polls[0]=22;myron_gpu_short_polls[1]=11;
 myron_gpu_view_log[7]={10,9,8,1,9,4096,1,888,2,1};myron_gpu_failure_ms[3]=890;
 strcpy(native_adreno_client_text[3].text,"allocation refused");
 myron_gpu_runtime(&out);assert(out.available&&out.opens==7&&out.calls==99&&out.submitted==9&&out.retired==8&&out.poisoned&&!locked);
 assert(out.pool[3]==200&&out.clients[4][2]==11&&out.methods[19][1]==7&&out.waits[3]==UINT64_C(12345678901));
 assert(out.overflow[0]==4096&&!strcmp(out.owners[7].name,"PosterBoard")&&!strcmp(out.failures[3].text,"allocation refused"));
 assert(out.short_polls[0]==22&&out.short_polls[1]==11);
 assert(out.views[7].query==2&&out.views[7].info==1);
 assert(out.views[7].cpu==10&&out.views[7].created==9&&out.views[7].reused==8&&out.views[7].failed==1);
 assert(out.views[7].bytes==4096&&out.views[7].ms==888&&out.failure_ms[3]==890);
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
 assert(!out.views[7].cpu&&!out.failure_ms[3]);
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
