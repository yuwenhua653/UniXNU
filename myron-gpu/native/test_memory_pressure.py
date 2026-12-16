#!/usr/bin/env python3
"""Exercise actual staged BO allocation/release against IOKit failure peers."""
import argparse
import os
from pathlib import Path
import subprocess
import tempfile
from prepare_sources import stage

p=argparse.ArgumentParser();p.add_argument('--references',type=Path,required=True);p.add_argument('--cxx',default='c++');a=p.parse_args()
here=Path(__file__).resolve().parent
fixture=(a.references/'NativeAdreno/tests').resolve()
with tempfile.TemporaryDirectory() as temp:
    root=Path(temp);stage(a.references,root/'src');driver=root/'src/NativeAdreno'
    client=(driver/'NativeAdrenoUserClient.cpp').read_text()
    bodies=[]
    for name in ('open','close','allocBoInner'):
        start=client.index('IOReturn NativeAdrenoUserClient::'+name+'(')
        end=client.index('\n}\n', start)+3
        bodies.append(client[start:end])
    (root/'bo_client.inc').write_text('\n'.join(bodies))
    exe=root/'bo-preference'
    subprocess.run([a.cxx,'-std=c++20','-Werror','-fsanitize=address,undefined','-g','-O1',
                    '-I',root,here/'test_bo_preference.cpp','-o',exe],check=True)
    subprocess.run([exe],check=True)
    for name in ('IOKit/IOTypes.h','IOKit/IOLib.h','IOKit/IOBufferMemoryDescriptor.h','kern/task.h'):
        path=root/'include'/name;path.parent.mkdir(parents=True,exist_ok=True)
        path.write_text('#include "XnuMemoryFixture.h"\n')
    vm_header=root/'include/mach/vm_param.h'
    vm_header.parent.mkdir()
    vm_header.write_text('#pragma once\n#include <stdint.h>\nextern uint64_t max_mem;\n')
    (root/'include/HostTypes.h').write_text('#pragma once\nusing IODirection=unsigned;\nconstexpr unsigned kIOMemoryPersistent=0x10000;\n')
    # Host has no ARM cache barrier; the only substitution is this architecture
    # primitive. Actual allocator, cleanup, counters and budget run unchanged.
    memory=(driver/'NativeAdrenoMemory.cpp').read_text()
    assert memory.count('__asm__ volatile("dsb sy":::"memory")')==1
    (driver/'NativeAdrenoMemory.cpp').write_text(memory.replace('__asm__ volatile("dsb sy":::"memory")','((void)0)'))
    baseline=(fixture/'test_memory.cpp').read_text().replace('int main()','int baseline_main()')
    # Use the real span walker and replace only the architecture operations.
    # The host records each issued line, including the operation and ordering.
    cache=(here/'MyronGpuCache.h').read_text()
    for instruction,call in [
        ('"mrs %0, ctr_el0":"=r"(ctr)', 'ctr=mockCtr'),
        ('"dsb sy":::"memory"', 'mockBarrier()'),
        ('"dc cvac, %0"::"r"(address):"memory"', 'mockLine(address,NativeAdrenoClean)'),
        ('"dc civac, %0"::"r"(address):"memory"', 'mockLine(address,NativeAdrenoCleanInvalidate)'),
        ('"dc ivac, %0"::"r"(address):"memory"', 'mockLine(address,NativeAdrenoInvalidate)')]:
        cache=cache.replace('__asm__ volatile('+instruction+')',call)
    assert '__asm__' not in cache
    (driver/'MyronGpuCache.h').write_text(cache)
    (root/'include/kern/clock.h').write_text('#pragma once\n')
    (root/'include/kern/cpu_data.h').write_text(r'''
#pragma once
#include <cassert>
using vm_offset_t=uintptr_t;
inline unsigned pinned=0,barriers=0,batches=0,batchPages=0;
inline uint64_t mockCtr=4u<<16,failPage=0;
inline std::vector<uintptr_t> addresses;
inline std::vector<unsigned> operations;
inline uint64_t mach_absolute_time(){static uint64_t ticks;return ++ticks;}
inline void disable_preemption(){assert(!pinned);pinned=1;batchPages=0;++batches;}
inline void enable_preemption(){assert(pinned && !(barriers&1));pinned=0;}
inline void mockBarrier(){assert(pinned);++barriers;}
inline void mockLine(uintptr_t address,unsigned op){
 assert(pinned && (barriers&1));addresses.push_back(address);operations.push_back(op);
}
''')
    test_cache=r'''
#include "MyronGpuCache.h"
extern "C" {
 uint64_t gPhysBase=0x30000000u,gPhysSize=0x10000000u;
 volatile uint64_t native_adreno_cache_stats[5]={};
 vm_offset_t phystokv(uint64_t page){
  CHECK(pinned && (barriers&1) && ++batchPages<=64);
  CHECK(page>=gPhysBase && page-gPhysBase<gPhysSize);
  return page==failPage?0:page+0x10000000u;
 }
}
static void check_cache(){
 const size_t page=4096;
 reset();NativeAdrenoMemory imported;
 CHECK(imported.importTask(&imported,0x100000,132*page,40,132*page)==0);
 CHECK(imported.spanCount()==132);
 CHECK(imported.publishForDevice(page,130*page,false)==0);
 CHECK(!pinned && batches==3 && barriers==6 && addresses.size()==130*64);
 CHECK(!fixture.physical_calls && native_adreno_cache_stats[1]==130*page);
 for(size_t j=0;j<addresses.size();++j){
  CHECK(addresses[j]==0x40000000u+2*page*(1+j/64)+(j%64)*64);
  CHECK(operations[j]==NativeAdrenoClean);
 }
 CHECK(imported.acquireDeviceWrites(page,64*page)==0);
 CHECK(!pinned && batches==4 && barriers==8 && addresses.size()==194*64);
 for(size_t j=130*64;j<addresses.size();++j)CHECK(operations[j]==NativeAdrenoCleanInvalidate);
 CHECK(imported.release()==0);
 NativeAdrenoPhysicalSpan spans[]={{0,gPhysBase,3*page},{3*page,gPhysBase+9*page,page},
                                   {4*page,gPhysBase-2*page,page},{5*page,gPhysBase+16*page,2*page}};
 addresses.clear();operations.clear();mockCtr=5u<<16;
 CHECK(myronCacheSpans(spans,4,2*page,4*page,NativeAdrenoInvalidate)==0);
 CHECK(addresses.size()==3*32 && operations.back()==NativeAdrenoInvalidate);
 CHECK(addresses[0]==0x40000000u+2*page && addresses[32]==0x40000000u+9*page &&
       addresses[64]==0x40000000u+16*page);
 CHECK(!pinned && batches==5 && barriers==10);
 // An unresolved second page must still close the batch and release the CPU.
 failPage=gPhysBase+9*page;
 CHECK(myronCacheSpans(spans,4,2*page,4*page,NativeAdrenoClean)==kIOReturnUnsupported);
 CHECK(!pinned && batches==6 && barriers==12 && addresses.size()==4*32);
 CHECK(native_adreno_cache_stats[3]==3);
 mockCtr=11u<<16;
 CHECK(myronCacheSpans(spans,4,0,page,NativeAdrenoClean)==kIOReturnUnsupported);
 CHECK(!pinned && batches==7 && barriers==12);
 mockCtr=4u<<16;
 CHECK(myronCacheSpans(spans,4,0,8*page,NativeAdrenoClean)==kIOReturnBadArgument);
 CHECK(myronCacheSpans(spans,4,2,page,NativeAdrenoClean)==kIOReturnBadArgument);
 CHECK(myronCacheSpans(spans,4,SIZE_MAX-page+1,page,NativeAdrenoClean)==kIOReturnBadArgument);
 for(auto bad:{2u,4u}) {
  spans[1].offset=bad*page;
  CHECK(myronCacheSpans(spans,4,0,4*page,NativeAdrenoClean)==kIOReturnBadArgument);
 }
 spans[1]={3*page,UINT64_MAX-page+1,page};
 CHECK(myronCacheSpans(spans,4,0,4*page,NativeAdrenoClean)==kIOReturnBadArgument);
 CHECK(!pinned && batches==7 && barriers==12);
 puts("PASS fragmented imports: exact cache lines and clipping, 130 pages in 3 batches, all barriers, failures and bounds");
}
'''
    test=root/'test.cpp'
    test.write_text(baseline+test_cache+'''
#include "MyronGpuSharedMemory.h"
#include <mach/vm_param.h>
uint64_t max_mem = UINT64_C(2) << 30;
extern "C" volatile uint32_t myron_gpu_overflow_stats[4];
int main(){
 check_cache();
 constexpr uint64_t mib=UINT64_C(1)<<20, large=UINT64_C(4)<<30;
 CHECK(myron_gpu_reservation_mib(large-1,256,false)==256);
 CHECK(myron_gpu_reservation_mib(large,256,false)==320);
 CHECK(myron_gpu_reservation_mib(large,256,true)==256);
 CHECK(myron_gpu_reservation_mib(large,64,true)==64);
 CHECK(myron_gpu_reservation_mib(large,512,true)==256);
 CHECK(myron_gpu_remaining_overflow_bytes(large,320*mib)==192*mib);
 CHECK(myron_gpu_remaining_overflow_bytes(large,256*mib)==256*mib);
 CHECK(myron_gpu_remaining_overflow_bytes(large,128*mib)==256*mib);
 CHECK(myron_gpu_remaining_overflow_bytes(large-1,256*mib)==128*mib);
 CHECK(!myron_gpu_remaining_overflow_bytes(large,UINT64_MAX));
 for(unsigned pool=16;pool<=320;pool+=16)
   CHECK(pool*mib+myron_gpu_remaining_overflow_bytes(large,pool*mib)<=512*mib);
 constexpr size_t half=MYRON_GPU_OVERFLOW_BYTES/2;
 // No reserved pool: exercise the same fallback the exhausted pool takes.
 NativeAdrenoMemory a,b,c;
 CHECK(a.allocate(half,40,false,half,true)==0);
 CHECK(b.allocate(half,40,false,half,true)==0);
 CHECK(myron_gpu_overflow_stats[0]==MYRON_GPU_OVERFLOW_BYTES);
 CHECK(myron_gpu_overflow_stats[1]==MYRON_GPU_OVERFLOW_BYTES);
 CHECK(myron_gpu_overflow_stats[2]==2);
 auto made=fixture.created;
 CHECK(c.allocate(4096,40,false,4096,true)==kIOReturnNoResources);
 CHECK(fixture.created==made);
 CHECK(myron_gpu_overflow_stats[3]==1);
 CHECK(a.holdForDevice()==0 && a.release()==kIOReturnBusy);
 CHECK(myron_gpu_overflow_stats[0]==MYRON_GPU_OVERFLOW_BYTES);
 CHECK(a.retireAfterQuiescence()==0 && a.release()==0);
 CHECK(c.allocate(4096,40,false,4096,true)==0);
 CHECK(myron_gpu_overflow_stats[2]==3);
 CHECK(b.release()==0 && c.release()==0 && !myron_gpu_overflow_stats[0]);
 CHECK(c.release()==0 && !myron_gpu_overflow_stats[0]);
 // Diagnostic counters retain unsigned wrap semantics; byte accounting
 // remains independent of their rollover.
 myron_gpu_overflow_stats[2]=UINT32_MAX;
 CHECK(c.allocate(4096,40,false,4096,true)==0);
 CHECK(myron_gpu_overflow_stats[2]==0 && myron_gpu_overflow_stats[0]==4096);
 CHECK(c.release()==0 && !myron_gpu_overflow_stats[0]);
 myron_gpu_overflow_stats[3]=UINT32_MAX;
 CHECK(c.allocate(MYRON_GPU_OVERFLOW_BYTES+4096,40,false,MYRON_GPU_OVERFLOW_BYTES+4096,true)==kIOReturnNoResources);
 CHECK(myron_gpu_overflow_stats[3]==0 && !myron_gpu_overflow_stats[0]);
 // Exercise the shared cap on the 4 GiB profile using the same allocator.
 max_mem=(UINT64_C(4)<<30)-1;
 CHECK(myron_gpu_shared_overflow_bytes(max_mem)==MYRON_GPU_OVERFLOW_BYTES);
 ++max_mem;
 CHECK(myron_gpu_shared_overflow_bytes(max_mem)==2*MYRON_GPU_OVERFLOW_BYTES);
 NativeAdrenoMemory group[4];
 for(auto &bo:group)CHECK(bo.allocate(half,40,false,half,true)==0);
 CHECK(myron_gpu_overflow_stats[0]==2*MYRON_GPU_OVERFLOW_BYTES);
 CHECK(c.allocate(4096,40,false,4096,true)==kIOReturnNoResources);
 CHECK(group[1].release()==0 && c.allocate(half,40,false,half,true)==0);
 for(auto &bo:group)CHECK(bo.release()==0);
 CHECK(c.release()==0 && !myron_gpu_overflow_stats[0]);
 // Allocation/prepare/metadata/cache failures must roll back the charge.
 for(unsigned failure=0;failure<4;++failure){
  reset();NativeAdrenoMemory m;
  fixture.allocation_fail=failure==0;fixture.prepare_fail=failure==1;
  fixture.metadata_fail=failure==2;fixture.cache_fail_call=failure==3?1:0;
  CHECK(m.allocate(16384,40,false,16384,true)!=0);
  CHECK(!myron_gpu_overflow_stats[0] && fixture.live.empty());
 }
 reset();NativeAdrenoMemory m;
 CHECK(m.allocate(16384,40,false,16384,true)==0);
 fixture.complete_fail=true;CHECK(m.release()!=0 && m.quarantined());
 CHECK(myron_gpu_overflow_stats[0]==16384);
 // Quarantined pages remain charged; never recycle DMA-unsafe memory.
 CHECK(m.release()==kIOReturnBusy && myron_gpu_overflow_stats[0]==16384);
 discardFixtureAfterQuarantine();myron_gpu_overflow_stats[0]=0;
 reset();
 CHECK(NativeAdrenoMemory::reservePool(40,320*mib+4096)==kIOReturnBadArgument);
 CHECK(NativeAdrenoMemory::reservePool(40,UINT64_C(1)<<32)==kIOReturnBadArgument);
 CHECK(!fixture.created && !NativeAdrenoMemory::poolBytes());
 fixture.contiguous_limit=256*mib;
 CHECK(NativeAdrenoMemory::reservePool(40,320*mib)==kIOReturnSuccess);
 CHECK(NativeAdrenoMemory::poolBytes()==256*mib && fixture.created==1);
 CHECK(myron_gpu_remaining_overflow_bytes(large,NativeAdrenoMemory::poolBytes())==256*mib);
 puts("PASS shared BO overflow: 2/4 GiB caps, reuse, failures, DMA holds, quarantine");
 return 0;
}
''')
    exe=root/'test'
    # C++17 missed the production compiler's deprecated volatile increments.
    # Exercise C++20 with warnings fatal before the expensive native build.
    subprocess.run([a.cxx,'-std=c++20','-Werror','-Wno-return-type','-fsanitize=address,undefined','-g','-O1','-include',root/'include/HostTypes.h',
        '-I',root/'include','-I',fixture,'-I',driver,'-I',here,test,driver/'NativeAdrenoMemory.cpp','-o',exe],check=True)
    subprocess.run([exe],check=True,env=dict(os.environ,ASAN_OPTIONS='detect_leaks=0'))
