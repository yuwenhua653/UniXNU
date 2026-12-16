#!/usr/bin/env python3
"""Exercise the generated GOP map fallback, timing formatter and output bounds."""
import argparse
from pathlib import Path
import subprocess
import tempfile

p=argparse.ArgumentParser()
p.add_argument('--device',type=Path,required=True)
p.add_argument('--cxx',default='c++')
a=p.parse_args()
display=a.device/'display'
source=(display/'NativeLegacyDisplay.cpp').read_text()
probe=(display/'MyronDisplayProbe.cpp').read_text()
begin=source.index('        unsigned scanoutMode=')
mapping=source[begin:source.index('        bool valid=',begin)]
begin=probe.index('volatile uint32_t myron_display_stage')
globals=probe[begin:probe.index('\n}\nstatic IOService',begin)].replace('static uint32_t openCompletions;','')
begin=probe.index('extern "C" size_t myron_display_snapshot(')
formatter=probe[begin:probe.index('// Functional hand-off:',begin)]
begin=probe.index('extern "C" void myron_display_mapping_observed(')
callbacks=probe[begin:probe.index('extern "C" void native_legacy_vsync_observed(',begin)]
callbacks=callbacks.replace('uint64_t hz;__asm__ volatile("mrs %0, cntfrq_el0":"=r"(hz));','uint64_t hz=19200000;')
assert '__asm__' not in callbacks
assert 'mdpMap=memory?memory->map(kIOMapAnywhere|kIOMapInhibitCache):nullptr;' in source
assert source.count('native_legacy_copy_timing_observed(copyEnd-copyStart,')==4
assert source.count('myron_display_not_ready(')==8
for site in range(1,8):
    assert source.count(f'myron_display_not_ready({site});native_legacy_transfer_observed(kIOReturnNotReady,request,0);return;')==1
begin=probe.index('static bool acquire_console(')
handoff=probe[begin:probe.index('extern "C" bool native_legacy_gop_mapping_observed',begin)]
# No frame tracing, redundant GPU query or center-pixel read on this board.
assert 'if(native_gpu_trace_enabled() && !native_legacy_ring)' in source
assert 'if(native_gpu_trace_enabled())noteSurface(surface,memory);' in source
assert 'if(half && native_gpu_trace_enabled())' in source
note=source[source.index('    void note(unsigned event'):source.index('    uint64_t sinceValidated')]
assert note.index('if(!native_legacy_ring_cap)return;')<note.index('native_adreno_fences(')
kick=source[source.index('    void kickOnce()'):source.index('    void finishGpuSwap(')]
assert kick.index('if(!gpuWrote(request))')<kick.index('if(!convertHalfRows(')<kick.index('myron_half_dark_grid(')
assert kick.index('myron_half_dark_grid(')<kick.index('OSSafeReleaseNULL(source);transferred=true;countFormat(9);')
assert kick.count('myron_display_frame(')==4
fixture=r'''
#include <cstdint>
#include "MyronHalfScanout.h"
#include <cstddef>
#include <cstdio>
#include <cstring>
#include <cassert>
using IOReturn=int;using task_t=void*;
GLOBALS
volatile uint32_t native_legacy_swapstat[16];
volatile uint32_t native_legacy_direct[14];
CALLBACKS
FORMATTER
static bool inIRQ,interrupts=true;
static unsigned prepares,cancels,sleeps,succeedAt;
bool ml_at_interrupt_context(){return inIRQ;}
bool ml_get_interrupts_enabled(){return interrupts;}
int myron_boot_progress_prepare_scanout(){return ++prepares==succeedAt;}
void myron_boot_progress_cancel_scanout(){++cancels;}
void IOSleep(unsigned ms){assert(ms==1);++sleeps;}
HANDOFF
enum {kIOMapWriteCombineCache=0x400,kIOMapInhibitCache=0x100};
struct IOMemoryMap {} mapped;
struct Provider {
 bool wc=true,device=true;unsigned calls=0,flags[2]{};
 IOMemoryMap *mapDeviceMemoryWithIndex(unsigned index,unsigned mode){
  assert(index==0&&calls<2);flags[calls++]=mode;
  return (mode==kIOMapWriteCombineCache?wc:device)?&mapped:nullptr;
 }
};
bool requestMap(Provider *provider){MAPPING return true;}
int main(){
 uint8_t flat[2*16*8+3]={},table[65536]={};
 table[1]=7;table[2]=8;
 assert(myron_half_dark_grid(flat+1,sizeof(flat)-1,16*8+1,16,2,table));
 flat[1+16*8+1+15*8+4]=1;
 assert(myron_half_dark_grid(flat+1,sizeof(flat)-1,16*8+1,16,2,table));
 flat[1+16*8+1+15*8+4]=2;
 assert(!myron_half_dark_grid(flat+1,sizeof(flat)-1,16*8+1,16,2,table));
 assert(!myron_half_dark_grid(flat,7,8,1,1,table));
 assert(!myron_half_dark_grid(flat,128,UINT64_MAX,1,2,table));
 myron_display_frame(0,0,0);myron_display_frame(3,100,16999);
 myron_display_frame(2,1300,17000);myron_display_frame(2,2300,100);
 myron_display_frame(3,101300,120);assert(darkReturns==1 && !blankReturns);
 myron_display_frame(0,110000,10);myron_display_frame(3,210001,0);
 assert(!blankReturns);
 myron_display_frame(2,215000,0);myron_display_frame(0,216000,0);
 myron_display_frame(3,217000,0);assert(blankReturns==1 && darkReturns==1);
 myron_display_frame(2,240000,0);myron_display_frame(1,242000,0);
 myron_display_frame(3,243000,UINT64_MAX);
 assert(blankReturns==1 && darkReturns==1 && darkFrames==4 && lateCopies==2 && maxAgeUs==UINT32_MAX);
 myron_display_fence_poll(200,0);myron_display_fence_poll(1000,1);
 myron_display_fence_poll(500,1);myron_display_fence_poll(200,2);
 myron_display_fence_poll(0,3);
 assert(provenReady==1);
 assert(pendingPolls==1 && lockMissPolls==2 && otherPolls==1);
 assert(shortFencePolls==2 && mediumFencePolls==1 && longFencePolls==1);
 Provider p;
 assert(requestMap(&p)&&p.calls==1&&p.flags[0]==kIOMapWriteCombineCache&&scanoutMapRequest==kIOMapWriteCombineCache);
 p=Provider{};p.wc=false;
 assert(requestMap(&p)&&p.calls==2&&p.flags[1]==kIOMapInhibitCache&&scanoutMapRequest==kIOMapInhibitCache);
 p=Provider{};p.wc=p.device=false;
 assert(!requestMap(&p)&&p.calls==2&&!scanoutMapRequest);
 native_legacy_copy_timing_observed(19200,12518400);
 native_legacy_copy_timing_observed(9600,12);
 assert(copySamples==2&&copyLastTicks==9600&&copyMaxTicks==19200&&copyTotalTicks==28800&&copyCounterHz==19200000);
 assert(copyTotalBytes==12518412);
 for(unsigned i=0;i<5;++i)myron_display_copy_path_observed(i);
 for(unsigned i=0;i<4;++i)assert(copyPaths[i]==1);
 for(unsigned i=0;i<9;++i)myron_display_not_ready(i);
 for(unsigned i=0;i<7;++i)assert(transferNotReady[i]==1);
 for(auto &row:firstOpens){row={UINT32_MAX,INT32_MAX,-1,1};}
 copyTotalBytes=copyTotalTicks=copyMaxTicks=copyLastTicks=UINT64_MAX;
 char text[1537];
 assert(myron_display_snapshot(nullptr,10)==0);
 for(size_t cap=0;cap<=1536;++cap){
  memset(text,0x55,sizeof text);size_t n=myron_display_snapshot(text,cap);
  assert(text[cap]==0x55);if(cap)assert(n<cap&&text[n]==0);else assert(!n);
 }
 size_t n=myron_display_snapshot(text,1536);assert(n<1535);
 assert(strstr(text,"display_copy map_request=")&&strstr(text,"display_open[7]"));
 assert(strstr(text,"display_frames dark_grid=4 dark_return=1 blank_return=1 age_ge_17ms=2"));
 assert(strstr(text,"dark_ms=1 blank_ms=215 max_age_at_ms=243\n"));
 assert(strstr(text,"display_poll_reason pending=1 lock_miss=2 unknown=1 bo_ready=1\n"));
 assert(strstr(text,"display_lag first_lit_ms=0 n60=5 slow50_60=1 n_after=0 slow50_after=0 dark_us=100000 blank_us=2000\n"));
 myron_display_frame(3,60000099,49999);myron_display_frame(3,60000100,50000);
 assert(presentN[0]==6 && slow50[0]==1 && presentN[1]==1 && slow50[1]==1);
 assert(strstr(text,"display_not_ready sites=1/1/1/1/1/1/1 handoff=0"));
 inIRQ=true;assert(!native_legacy_prepare_scanout()&&handoffObservation==1&&!prepares);
 inIRQ=false;interrupts=false;
 assert(!native_legacy_prepare_scanout()&&handoffObservation==2&&!prepares);
 interrupts=true;assert(!native_legacy_prepare_scanout()&&handoffObservation==3);
 assert(prepares==32&&sleeps==32&&cancels==1);
 prepares=sleeps=0;succeedAt=3;
 assert(!native_legacy_try_scanout() && handoffObservation==5 && prepares==1 && !sleeps && cancels==1);
 assert(!native_legacy_try_scanout() && handoffObservation==5 && prepares==2 && !sleeps);
 assert(native_legacy_try_scanout() && handoffObservation==4 && prepares==3 && !sleeps);
 prepares=sleeps=0;
 assert(native_legacy_prepare_scanout()&&handoffObservation==4&&prepares==3&&sleeps==2&&cancels==1);
 puts("PASS generated GOP mapping fallback, original MMIO mapping, four copy paths, timing and snapshot bounds");
}
'''.replace('GLOBALS',globals).replace('CALLBACKS',callbacks).replace('FORMATTER',formatter).replace('MAPPING',mapping).replace('HANDOFF',handoff)
with tempfile.TemporaryDirectory() as tmp:
    src=Path(tmp)/'test.cpp';exe=Path(tmp)/'test';src.write_text(fixture)
    subprocess.run([a.cxx,'-std=c++17','-Wall','-Wextra','-Werror','-fsanitize=undefined','-I',display,src,'-o',exe],check=True)
    subprocess.run([exe],check=True)
