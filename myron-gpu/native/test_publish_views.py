#!/usr/bin/env python3
"""Verify actual cached-view draining against XNU's retained-map return contract."""
import argparse
from pathlib import Path
import subprocess
import tempfile
from prepare_sources import stage


def check(references, cxx):
    with tempfile.TemporaryDirectory(prefix='myron-publish-views-') as tmp:
        root=Path(tmp);stage(references,root/'source')
        source=(root/'source/NativeAdreno/NativeAdrenoPublish.cpp').read_text()
        start=source.index('void AGXDeviceUserClient::dropViews(')
        code=source[start:source.index('IOReturn AGXDeviceUserClient::clientClose()',start)]
        fixture=r'''
#include <cassert>
#include <cstdint>
#include <cstddef>
#include <cstdio>
#include <vector>
using IOReturn=int;
struct {void *lock;}g;
bool locked=false;
void IOLockLock(void*){assert(!locked);locked=true;}
void IOLockUnlock(void*){assert(locked);locked=false;}
struct {unsigned forced_unmaps=0;}native_adreno_metal_diag;
struct IOMemoryMap {
 bool mapped=true;int refs=1,error=0;unsigned unmaps=0,releases=0;
 int unmap(){assert(!locked);++unmaps;if(!error)mapped=false;return error;}
 void release(){assert(!locked && refs>0);--refs;++releases;}
};
struct IOMemoryDescriptor {
 unsigned releases=0;std::vector<IOMemoryMap*> maps;
 void release(){assert(!locked && maps.empty());++releases;}
};
class AGXDeviceUserClient {
public:
 struct View {uint32_t token;IOMemoryDescriptor *descriptor;};
 enum {MaxViews=4};View views_[MaxViews]{};IOReturn view_error_=0;
 IOMemoryMap *removeMappingForDescriptor(IOMemoryDescriptor *d){
  assert(!locked);
  if(d->maps.empty())return nullptr;
  auto *map=d->maps.back();d->maps.pop_back();
  // XNU retains then removes its collection reference: returned +1 stays live.
  return map;
 }
 void dropViews(uint32_t);
};
CODE
int main(){
 AGXDeviceUserClient c;IOMemoryDescriptor a,b;IOMemoryMap one,two,three;
 two.refs=2; // An independent holder must not keep a forced mapping usable.
 a.maps={&one,&two};b.maps={&three};c.views_[0]={3,&a};c.views_[1]={4,&b};
 c.dropViews(99);assert(!a.releases && !b.releases && one.mapped && two.mapped);
 c.dropViews(3);assert(!one.mapped && !two.mapped && three.mapped);
 assert(one.refs==0 && two.refs==1 && one.releases==1 && two.releases==1 && a.releases==1);
 assert(!c.views_[0].descriptor && c.views_[1].descriptor==&b && native_adreno_metal_diag.forced_unmaps==2);
 c.dropViews(3);assert(a.releases==1);c.dropViews(0);assert(!three.mapped && b.releases==1 && !three.refs);
 IOMemoryDescriptor bad;IOMemoryMap failed,later;failed.error=31;later.error=32;
 bad.maps={&later,&failed};c.views_[0]={5,&bad};c.dropViews(0);
 assert(c.view_error_==31 && failed.releases==1 && later.releases==1 && bad.releases==1);
 assert(native_adreno_metal_diag.forced_unmaps==3 && !locked);
 puts("PASS: actual view removal, retained-map references, explicit revocation with another holder, token isolation and unmap failure quarantine");
}
'''.replace('CODE',code)
        path=root/'views.cpp';path.write_text(fixture)
        subprocess.run([cxx,'-std=c++17','-Wall','-Wextra','-Werror','-Wno-address','-fsanitize=undefined',path,'-o',root/'views'],check=True)
        subprocess.run([root/'views'],check=True)

        # Run the driver method itself. Method 13 succeeded before this call.
        # A refused view and an IOKit map failure *after* this call must stay
        # distinguishable, including on the very first BO of a new client.
        start=source.index('IOReturn AGXDeviceUserClient::clientMemoryForType(')
        end=source.index('/* Fence waits as the callers see them',start)
        header=(root/'source/NativeAdreno/NativeAdrenoUserClient.h').read_text()
        start_peak=header.index('uint64_t windowPeak() const {')
        peak=header[start_peak:header.index('}',start_peak)+1]
        stats=source[source.index('struct MyronViewStats {'):source.index('static MyronViewStats myron_gpu_view_log')]
        fixture=r'''
#include <cassert>
#include <cstdint>
#include <cstdio>
#include <cstddef>
using IOReturn=int;
using UInt32=uint32_t;
using IOOptionBits=uint32_t;
enum {kIOReturnSuccess=0,kIOReturnBadArgument,kIOReturnNotFound,kIOReturnNotReady,
      kIOReturnNoMemory,kIOReturnNoResources,kIOMapAnywhere=1,kIOMapInhibitCache=2,
      kIODirectionInOut=4,kIOMemoryTypePhysical64=8,NativeAdrenoScanoutType=256,NativeAdrenoMailboxType=257};
bool locked=false, failTable=false, failDescriptor=false, failRanges=false;
unsigned arrayRequests=0,singleRequests=0;
uint64_t now=1000;
struct Clock {uint64_t(*now_us)(void*)=[](void*){assert(locked);return now;};void *cookie=nullptr;};
struct {void *lock;Clock clock;} g;
void IOLockUnlock(void*){assert(locked);locked=false;}
uint32_t native_adreno_view_diag[6];
struct {uint32_t mb_maps;} native_adreno_metal_diag;
struct IOAddressRange{uint64_t address,bytes;};
struct NativeAdrenoMemory {
 struct Span {uint64_t physical,bytes;} table[2]={{4096,4096},{12288,4096}};
 size_t count=2;
 size_t spanCount(){return count;}
 size_t bytes(){return table[0].bytes+(count==2?table[1].bytes:0);}
 Span *spans(){return table;}
};
struct Core{NativeAdrenoMemory bo;NativeAdrenoMemory *memoryForToken(unsigned t){return t==3?&bo:nullptr;}};
struct IOMemoryDescriptor {
 int refs=1;
 void retain(){assert(refs);++refs;}
 void release(){assert(refs);if(!--refs)delete this;}
 static IOMemoryDescriptor *withAddressRange(uint64_t phys,uint64_t size,IOOptionBits flags,void*){
  ++singleRequests;
  assert(phys==UINT64_C(0x210001000)&&(size==8192||size==4096)&&flags==(kIODirectionInOut|kIOMemoryTypePhysical64));
  return failDescriptor?nullptr:new IOMemoryDescriptor;
 }
 static IOMemoryDescriptor *withAddressRanges(IOAddressRange *r,UInt32 n,IOOptionBits,void*){
  assert(n==2 && r[1].address==12288);
  return failDescriptor?nullptr:new IOMemoryDescriptor;
 }
};
IOMemoryDescriptor *native_gop_handoff_memory(){return nullptr;}
IOMemoryDescriptor *gMailbox=nullptr;
void *gMailboxOwner=nullptr;
#define IONewZero(T,n) (failTable?nullptr:new T[n]{})
#define IONewData(T,n) (++arrayRequests,failRanges?nullptr:new T[n])
#define IODeleteData(p,T,n) delete[] p
STATS
struct AGXDeviceUserClient{
 bool live_=true,handoffOnly_=false;IOReturn view_error_=0;
 Core storage,*core_=&storage;
 MyronViewStats *view_stats_=nullptr;
 struct View{uint32_t token;IOMemoryDescriptor *descriptor;};
 enum {MaxViews=2};View *views_=nullptr;
 void lockCore(){assert(!locked);locked=true;}
 IOReturn clientMemoryForType(UInt32,IOOptionBits*,IOMemoryDescriptor**);
 ~AGXDeviceUserClient(){if(views_)for(size_t i=0;i<MaxViews;++i)if(views_[i].descriptor)views_[i].descriptor->release();delete[] views_;}
};
CLIENT_METHOD
int main(){
 struct Window {uint64_t window_start_,window_peak_; WINDOW_PEAK};
 Window w{0x60000000,0};
 assert(w.windowPeak()==0);
 w.window_peak_=0x68000000;
 assert((w.windowPeak()>>20)==128);
 w.window_start_=0;
 assert(w.windowPeak()==0x68000000);
 AGXDeviceUserClient c,b;MyronViewStats icons{},other{};c.view_stats_=&icons;b.view_stats_=&other;
 auto request=[](AGXDeviceUserClient &client,unsigned token,IOReturn result){
  IOOptionBits options=0;IOMemoryDescriptor *memory=nullptr;
  assert(client.clientMemoryForType(token,&options,&memory)==result && !locked);
  assert(bool(memory)==!result);if(memory){assert(options==3);memory->release();}
 };
 request(c,NativeAdrenoScanoutType,kIOReturnNotReady);
 assert(!icons.failed);
 failTable=true;request(c,3,kIOReturnNoMemory);failTable=false;
 assert(icons.failed==1&&icons.last==kIOReturnNoMemory&&!icons.spans);
 now=21999;failDescriptor=true;request(c,3,kIOReturnNoMemory);failDescriptor=false;
 assert(icons.failed==2 && icons.bytes==8192 && icons.spans==2 && icons.ms==21);
 c.storage.bo.count=1;c.storage.bo.table[0]={UINT64_C(0x210001000),4096};
 now=23000;request(c,3,0);now=30000;request(c,3,0);
 assert(icons.created==1 && icons.reused==1 && icons.last==kIOReturnNoMemory && icons.ms==21);
 assert(icons.bytes==8192 && icons.spans==2);
 c.view_error_=kIOReturnNotReady;request(c,4,kIOReturnNotReady);
 assert(icons.failed==3 && icons.last==kIOReturnNotReady && icons.ms==30 && !icons.bytes && !icons.spans);
 request(b,4,kIOReturnNotFound);
 assert(other.failed==1 && other.last==kIOReturnNotFound && !other.bytes && other.ms==30 && icons.failed==3);
 b.view_error_=kIOReturnNotReady;request(b,3,kIOReturnNotReady);
 assert(other.failed==2 && other.last==kIOReturnNotReady);
 AGXDeviceUserClient single,multi;MyronViewStats good{};multi.view_stats_=&good;
 now=39000;request(multi,3,0);
 assert(good.created==1 && !good.failed && good.bytes==8192 && good.spans==2 && good.ms==39);
 AGXDeviceUserClient overflow;
 failRanges=true;
 request(overflow,3,kIOReturnNoMemory);
 auto &bo=single.storage.bo;
 bo.count=1;bo.table[0]={UINT64_C(0x210001000),8192};
 unsigned before=arrayRequests,beforeSingle=singleRequests;
 failDescriptor=true;request(single,3,kIOReturnNoMemory);failDescriptor=false;
 request(single,3,0);request(single,3,0);
 assert(singleRequests==beforeSingle+2 && arrayRequests==before); // cache hit, no temporary array
 puts("PASS: 64-bit single range with array allocation disabled, descriptor failure, cache reuse");
 puts("PASS: actual per-owner descriptor creation, reuse, table/descriptor refusal, inactive token, clock and isolation");
}
'''.replace('WINDOW_PEAK',peak).replace('STATS',stats).replace('CLIENT_METHOD',source[start:end])
        path=root/'lookup.cpp';path.write_text(fixture)
        subprocess.run([cxx,'-std=c++20','-Wall','-Wextra','-Werror','-fsanitize=undefined',path,'-o',root/'lookup'],check=True)
        subprocess.run([root/'lookup'],check=True)

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--references',type=Path,required=True);p.add_argument('--cxx',default='c++')
    a=p.parse_args();check(a.references.resolve(),a.cxx)
