#!/usr/bin/env python3
"""Execute the staged IOKit dispatch/close and real lease validation over host peers."""
import argparse
from pathlib import Path
import subprocess
import tempfile
from prepare_sources import stage

HERE = Path(__file__).resolve().parent


def body(source, start, end):
    return source[source.index(start):source.index(end, source.index(start))]


def check(references, cxx):
    with tempfile.TemporaryDirectory(prefix='myron-publish-life-') as tmp:
        root = Path(tmp)
        stage(references, root/'source')
        pub = (root/'source/NativeAdreno/NativeAdrenoPublish.cpp').read_text()
        core = (root/'source/NativeAdreno/NativeAdrenoUserClient.cpp').read_text()
        unmap = body(core, 'IOReturn NativeAdrenoUserClient::cpuUnmap(', 'IOReturn NativeAdrenoUserClient::createQueue(')
        methods = body(pub, 'IOReturn AGXDeviceUserClient::run(', 'IOReturn AGXDeviceUserClient::action(')
        dispatch = body(pub, 'static IOReturn runCore(AGXDeviceUserClient *connection,', 'IOReturn AGXDeviceUserClient::run(')
        close = body(pub, 'IOReturn AGXDeviceUserClient::clientClose()', 'void AGXDeviceUserClient::free()')
        guards = body(pub, '    void lockCore() {', '    bool handoffOnly_=false;')
        status_header=(root/'source/NativeAdreno/NativeAdrenoStatus.h').read_text()
        counter=body(status_header,'struct NativeAdrenoStatusCounts {','#endif')
        attach=body(core,'IOReturn NativeAdrenoUserClient::attachStatus(', 'size_t NativeAdrenoUserClient::inputSize(')
        sample=body(pub,'static NativeAdrenoStatus myron_device_status', 'bool AGXDeviceUserClient::mount(bool kernel)')
        assert 'const IOReturn counter_status=core->attachStatus(&myron_device_status);' in pub
        fixture = r'''
#include <cassert>
#include <cstdint>
#include <cstddef>
#include <cstdio>
#include <cstring>
#include <mutex>
#include <condition_variable>
#include <thread>
#include <atomic>
#include <functional>
#include <initializer_list>
#include "NativeAdrenoABI.h"
using IOReturn=int;using task_t=void*;
enum {kIOReturnSuccess=0,kIOReturnBadArgument=1,kIOReturnNotReady=2,kIOReturnBusy=3,
 kIOReturnTimeout=4,kIOReturnUnsupported=5,THREAD_UNINT=1};
struct Lock {std::mutex mutex;std::condition_variable cv;} lock;
thread_local bool holding=false;
void IOLockLock(Lock *l){l->mutex.lock();assert(!holding);holding=true;}
void IOLockUnlock(Lock *l){assert(holding);holding=false;l->mutex.unlock();}
std::atomic<unsigned> sleepers{0};
void IOLockSleep(Lock *l,void*,int){
 assert(holding);++sleepers;
 std::unique_lock<std::mutex> guard(l->mutex,std::adopt_lock);l->cv.wait(guard);guard.release();
}
void IOLockWakeup(Lock *l,void*,bool){assert(holding);l->cv.notify_all();}
void *current_task(){return (void*)0x2222;}
void proc_selfname(char *p,size_t n){snprintf(p,n,"backboardd");}
struct Clock {void*cookie=nullptr;uint64_t(*now_us)(void*)=nullptr;int(*idle)(void*)=nullptr;};
COUNTER_TYPES
struct Backend {bool dead=false;uint32_t last=0,done=0;
 uint32_t lastSubmitted()const{assert(holding);return last;}
 uint32_t completedFence()const{assert(holding);return done;}
 bool poisoned()const{assert(holding);return dead;}} vm,submit,ring;
struct {bool published=true;Backend *vm=&::vm,*submit=&::submit,*ring=&::ring;Lock*lock=&::lock;Clock clock;bool kernel_client=true;bool slots[6]={};unsigned closed=0;} g;
SAMPLE_STATUS
struct NativeAdrenoClientRecord {unsigned closes=0,slot=0,peak_mib=0;} record;
NativeAdrenoClientRecord *clientRecord(const char*){assert(holding);return &record;}
struct {
 char pbf[64],report2[64],report[64];unsigned reports=0,inflight=0,inflight_since_calls=0,calls=0,
  last_selector=0,last_status=0,closes=0;
} native_adreno_metal_diag;
uint32_t myron_gpu_short_polls[2];
uint64_t mockTime=0,readyAt=0;
unsigned pollCount=0,pauseCount=0,idleCount=0;
void IODelay(unsigned us){assert(!holding && us>0 && us<=100 && !pauseCount);mockTime+=us;++pauseCount;}
uint64_t getTime(void*){return mockTime;}
int slowPause(void*){assert(!holding);++idleCount;mockTime+=1000;return 0;}
uint64_t native_adreno_wait_outer[4];uint32_t native_adreno_view_kept=0,native_adreno_export_stats[4];
enum {NativeAdrenoHandoffBase=0x7000,NativeAdrenoHandoffLast=0x7003,NativeAdrenoExportMethod=0x7100,
 NativeAdrenoExportMaxPiece=3968,NativeAdrenoMaxClients=6};
int native_gop_handoff_call(uint32_t,void*,const void*,size_t,void*,size_t){return kIOReturnUnsupported;}
int boot_log_export_put(uint32_t,uint32_t,uint32_t,const void*,uint32_t){return -1;}
class NativeAdrenoUserClient {
public:
 struct Entry {uint64_t handle=17;unsigned token=3,mapping_leases=1;bool unreleasable=false;} entry;
 const NativeAdrenoStatus *status_=nullptr;
 IOReturn attachStatus(const NativeAdrenoStatus*);
 IOReturn status(NativeAdrenoAbiStatus*);
 bool open_=true;unsigned dispatches=0,imports=0,frees=0;int closeError=0;void *task=nullptr;
 Entry *find(uint64_t h){return h==entry.handle?&entry:nullptr;}
 IOReturn cpuUnmap(const NativeAdrenoAbiBoCpuUnmap*);
 unsigned mappingLeases(unsigned t){assert(holding);return t==entry.token?entry.mapping_leases:0;}
 IOReturn importBo(const NativeAdrenoAbiBoImport*,void*t,NativeAdrenoAbiBoAllocReply *r){
  assert(holding);++imports;task=t;r->handle=23;return 0;
 }
 IOReturn dispatch(unsigned m,const void *input,size_t,void*output,size_t,const Clock*){
  if(m==NativeAdrenoMethodGetStatus) {assert(holding);return status(static_cast<NativeAdrenoAbiStatus*>(output));}
  if(m==NativeAdrenoMethodWaitFence) {
   assert(holding && static_cast<const NativeAdrenoAbiWaitFence*>(input)->timeout_ns==0);
   ++pollCount;return mockTime>=readyAt?kIOReturnSuccess:kIOReturnTimeout;
  }
  assert(holding);
  if(m==NativeAdrenoMethodBoAlloc || m==NativeAdrenoMethodBoMap) {
   bool stable=g.published && !ring.dead && ring.last && ring.last==ring.done;
   assert(__atomic_load_n(&myron_completed_during_bo,__ATOMIC_ACQUIRE)==(stable?ring.last:0u));
  } else assert(!__atomic_load_n(&myron_completed_during_bo,__ATOMIC_ACQUIRE));
  ++dispatches;if(m==NativeAdrenoMethodBoFree)++frees;return 0;
 }
 uint64_t windowPeak(){return 4096;}
 IOReturn releaseAll(const Clock*,uint32_t){assert(holding);if(!closeError)entry.mapping_leases=0;return closeError;}
};
CORE_STATUS
CORE_UNMAP
struct AGXDeviceUserClient {
 struct Stats{uint32_t cpu=0;uint8_t query=0,info=0;} counters,*view_stats_=&counters;
 bool live_=true,view_teardown_=false;IOReturn view_error_=0,dropError=0;
 NativeAdrenoUserClient storage,*core_=&storage;
 bool kernel_=true;unsigned slot_=0;char name_[20]="kernel";int refs=1,terminates=0;
 unsigned drops=0;std::function<void()> dropping;
 GUARDS
 void dropViews(uint32_t){assert(!holding && view_teardown_);++drops;if(dropping)dropping();if(dropError)view_error_=dropError;}
 void release(){--refs;}
 void terminate(){++terminates;}
 IOReturn clientClose();
 IOReturn run(uint32_t,const void*,size_t,void*,size_t,task_t=nullptr);
};
AGXDeviceUserClient *gMailboxOwner=nullptr;
DISPATCH
METHODS
CLOSE
int main(){
 AGXDeviceUserClient c;
 g.clock={nullptr,getTime,slowPause};
 auto wait=[&](uint64_t timeout,uint64_t completion){
  mockTime=pauseCount=pollCount=idleCount=0;readyAt=completion;
  NativeAdrenoAbiWaitFence w{7,timeout};
  auto status=c.run(NativeAdrenoMethodWaitFence,&w,sizeof(w),nullptr,0);
  assert(w.timeout_ns==timeout && !holding);
  return status;
 };
 assert(wait(0,1)==kIOReturnTimeout && pollCount==1 && !pauseCount && !idleCount);
 assert(wait(1000000,0)==0 && pollCount==1 && !pauseCount && !idleCount);
 assert(wait(1000000,75)==0 && pollCount==2 && pauseCount==1 && mockTime==100 && !idleCount);
 assert(wait(1000000,777)==0 && pollCount==3 && pauseCount==1 && mockTime==1100 && idleCount==1);
 assert(wait(25000,30)==kIOReturnTimeout && pollCount==2 && mockTime==25 && !idleCount);
 assert(wait(2500000,5000)==kIOReturnTimeout && mockTime==3100 && idleCount==3 && pauseCount==1);
 assert(myron_gpu_short_polls[0]==4 && myron_gpu_short_polls[1]==1);
 {
  AGXDeviceUserClient a,b;
  NativeAdrenoAbiStatus reply{};
  auto readStatus=[&](AGXDeviceUserClient &client) {
   return client.run(NativeAdrenoMethodGetStatus,nullptr,0,&reply,sizeof reply);
  };
  assert(readStatus(a)==kIOReturnUnsupported); // unattached core still reports unsupported
  assert(!a.storage.attachStatus(&myron_device_status) && !b.storage.attachStatus(&myron_device_status));
  assert(!readStatus(a) && reply.faults==0 && reply.suspends==0); // all timeout cases above
  for(auto *backend:{&vm,&submit,&ring}) {
   myron_device_status=NativeAdrenoStatus{};
   backend->dead=true;
   assert(!readStatus(a) && reply.faults==1 && !reply.suspends);
   assert(!readStatus(b) && reply.faults==1 && !reply.suspends);
   backend->dead=false;
  }
  ring.dead=vm.dead=submit.dead=true;
  assert(!readStatus(b) && reply.faults==1);
  ring.dead=vm.dead=submit.dead=false;
  assert(!readStatus(a) && reply.faults==1);
  puts("PASS: attached GetStatus, timeouts, VM/submit/ring poison, monotonic shared context loss");
 }
 g.clock={};
 puts("PASS: real GPU dispatch, zero timeout, one short recheck, subsequent sleeps, no lock during wait");
 {
  AGXDeviceUserClient probe,other;
  auto query=[&](unsigned method){return probe.run(method,nullptr,0,nullptr,0);};
  for(auto method:{NativeAdrenoMethodBoAlloc,NativeAdrenoMethodBoMap}) {
   ring.last=ring.done=0;assert(!query(method));
   ring.last=24;ring.done=23;assert(!query(method));
   ring.done=24;ring.dead=true;assert(!query(method));ring.dead=false;
   g.published=false;assert(!query(method));g.published=true;
   assert(!query(method));
   assert(!__atomic_load_n(&myron_completed_during_bo,__ATOMIC_ACQUIRE));
  }
  assert(!query(NativeAdrenoMethodQuery));
  assert(probe.counters.query==1 && !probe.counters.info);
  probe.view_error_=kIOReturnBusy;
  assert(query(NativeAdrenoMethodGetDeviceInfo)==kIOReturnBusy && !probe.counters.info);
  probe.view_error_=0;
  assert(!query(NativeAdrenoMethodGetDeviceInfo) && probe.counters.info==1);
  for(unsigned i=0;i<300;++i)assert(!query(NativeAdrenoMethodQuery));
  assert(probe.counters.query==255 && probe.counters.info==1 && !probe.counters.cpu);
  assert(!other.counters.query && !other.counters.info);
  probe.view_stats_=nullptr;
  assert(!query(NativeAdrenoMethodGetDeviceInfo) && probe.counters.info==1);
 }
 assert(!c.run(NativeAdrenoMethodBoCpuMap,nullptr,0,nullptr,0) && c.counters.cpu==1);
 c.view_error_=kIOReturnBusy;
 assert(c.run(NativeAdrenoMethodBoCpuMap,nullptr,0,nullptr,0)==kIOReturnBusy && c.counters.cpu==1);
 c.view_error_=0;
 NativeAdrenoAbiBoCpuUnmap u{17,3,0};
 auto release=[&](size_t is=sizeof(NativeAdrenoAbiBoCpuUnmap),size_t os=0){return c.run(NativeAdrenoMethodBoCpuUnmap,&u,is,nullptr,os);};
 // Wrong handle, stale token, reserved bits and malformed records have no view side effects.
 for(unsigned which=0;which<6;++which){
  u={17,3,0};if(which==0)u.handle=99;if(which==1)u.token=4;if(which==2)u.reserved=1;
  if(which==5)c.storage.entry.mapping_leases=0;
  assert(release(which==3?sizeof u-1:sizeof u,which==4?1:0)!=0);
  assert(!c.drops && !c.view_teardown_);
 }
 c.storage.entry.mapping_leases=2;u={17,3,0};
 assert(!release() && c.storage.entry.mapping_leases==1 && !c.drops && native_adreno_view_kept==1);
 // Force another thread into BO free while IOKit is removing the last view.
 // It must sleep without retaining g.lock, then run only after removal.
 std::thread worker;std::atomic<bool> returned{false};
 c.dropping=[&]{
  unsigned before=sleepers.load();
  worker=std::thread([&]{assert(!c.run(NativeAdrenoMethodBoFree,nullptr,0,nullptr,0));returned=true;});
  while(sleepers.load()==before)std::this_thread::yield();
  assert(!returned && !c.storage.frees);
 };
 assert(!release());worker.join();assert(returned && c.storage.frees==1 && c.drops==1 && !c.view_teardown_);
 c.dropping={};
 assert(release()!=0 && c.drops==1); // Repeated last lease cannot destroy another view.
 NativeAdrenoAbiBoImport in{0x4000,0x4000};NativeAdrenoAbiBoAllocReply out{};
 assert(!c.run(NativeAdrenoMethodBoImport,&in,sizeof in,&out,sizeof out) && c.storage.task==current_task());
 assert(!c.run(NativeAdrenoMethodBoImport,&in,sizeof in,&out,sizeof out,(void*)0x7777));
 assert(c.storage.task==(void*)0x7777 && out.handle==23); // mailbox owner's address space
 unsigned imports=c.storage.imports;
 assert(c.run(NativeAdrenoMethodBoImport,&in,sizeof in-1,&out,sizeof out)!=0 && c.storage.imports==imports);
 // Close uses the same drain gate; a concurrent import resumes to NotReady,
 // instead of operating after the BOs were released.
 returned=false;c.dropping=[&]{
  unsigned before=sleepers.load();
  worker=std::thread([&]{assert(c.run(NativeAdrenoMethodBoImport,&in,sizeof in,&out,sizeof out)==kIOReturnNotReady);returned=true;});
  while(sleepers.load()==before)std::this_thread::yield();
  assert(!returned);
 };
 assert(!c.clientClose());worker.join();assert(!c.live_ && !c.view_teardown_ && c.terminates==1);
 assert(c.storage.imports==imports);c.dropping={};
 AGXDeviceUserClient last;last.kernel_=false;last.slot_=5;g.slots[5]=true;
 last.storage.closeError=kIOReturnBusy;
 assert(last.clientClose()==kIOReturnBusy && g.slots[5] && last.live_);
 last.storage.closeError=0;
 assert(!last.clientClose() && !g.slots[5] && !last.live_);
 AGXDeviceUserClient failed;failed.storage.closeError=kIOReturnBusy;
 assert(failed.clientClose()==kIOReturnBusy && failed.live_ && !failed.terminates && !failed.view_teardown_);
 failed.storage.closeError=0;assert(!failed.clientClose() && !failed.live_ && failed.terminates==1);
 AGXDeviceUserClient broken;broken.dropError=77;u={17,3,0};
 assert(broken.run(NativeAdrenoMethodBoCpuUnmap,&u,sizeof u,nullptr,0)==77);
 assert(broken.run(NativeAdrenoMethodBoFree,nullptr,0,nullptr,0)==77 && !broken.storage.frees);
 assert(broken.run(NativeAdrenoMethodBoImport,&in,sizeof in,&out,sizeof out)==77 && !broken.storage.imports);
 assert(broken.clientClose()==77 && broken.live_ && !broken.terminates);
 puts("PASS: production dispatch/close, real lease validation, final-view/free and close/import races, task identity and failed-close retry");
}
'''
        fixture = fixture.replace('CORE_UNMAP', unmap).replace('GUARDS', guards).replace('DISPATCH', dispatch).replace('METHODS', methods).replace('CLOSE', close)
        fixture=fixture.replace('COUNTER_TYPES',counter).replace('SAMPLE_STATUS',sample).replace('CORE_STATUS',attach)
        path=root/'lifecycle.cpp';path.write_text(fixture)
        subprocess.run([cxx,'-std=c++17','-Wall','-Wextra','-Werror','-pthread','-fsanitize=undefined',
                        '-I',root/'source/NativeAdreno',path,'-o',root/'lifecycle'],check=True)
        subprocess.run([root/'lifecycle'],check=True,timeout=15)


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--references',type=Path,required=True);p.add_argument('--cxx',default='c++')
    a=p.parse_args();check(a.references.resolve(),a.cxx)
