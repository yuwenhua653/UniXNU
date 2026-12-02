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
    test=root/'test.cpp'
    test.write_text(baseline+'''
#include "MyronGpuSharedMemory.h"
#include <mach/vm_param.h>
uint64_t max_mem = UINT64_C(2) << 30;
extern "C" volatile uint32_t myron_gpu_overflow_stats[4];
int main(){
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
