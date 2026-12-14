// Exercise the staged client's open/close and BO allocator. The peer records
// requested backing and simulates pressure without allocating physical pages.
#include <cassert>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <vector>

using IOReturn = int;
enum { kIOReturnSuccess, kIOReturnBusy, kIOReturnUnsupported, kIOReturnBadArgument,
       kIOReturnNoMemory, kIOReturnNotReady, kIOReturnNoResources };
enum { NativeAdrenoAbiVersion=1, NativeAdrenoClientMaxObjects=8, NativeAdrenoAbiMaxQueues=8,
       NativeAdrenoAbiMaxBoBytesShift=28, NativeAdrenoClientContiguousFirstBytes=65536 };
struct NativeAdrenoAbiBoAlloc { uint64_t bytes; uint32_t align_log2,contiguous; };
struct NativeAdrenoAbiBoAllocReply { uint64_t handle; };
struct Peer { bool poisoned() const {return false;} void requestContextReset() {} };
using NativeAdrenoVm=Peer;
using NativeAdrenoSubmit=Peer;
using NativeAdrenoRing=Peer;
#define IONewData(T,COUNT) new T[COUNT]
#define IODeleteData(P,T,COUNT) do {delete[] (P); (P)=nullptr;} while(0)
unsigned native_adreno_wc_enabled=1;

struct NativeAdrenoMemory {
    static inline bool reserved=true, pool_hit=false, fail_run=true, fail_pages=false, poison=false;
    static inline unsigned pool_hits=0;
    static inline std::vector<bool> requests;
    bool stuck;
    static size_t poolBytes() { return reserved ? 256u<<20 : 0; }
    IOReturn allocate(size_t bytes,unsigned bits,bool contiguous,size_t budget,bool pooled) {
        assert(bits==40 && budget==bytes && pooled && !stuck);
        requests.push_back(contiguous);
        if(reserved && pool_hit) {++pool_hits; return kIOReturnSuccess;}
        if(contiguous?fail_run:fail_pages) {stuck=poison;return kIOReturnNoMemory;}
        return kIOReturnSuccess;
    }
    bool quarantined() const { return stuck; }
    IOReturn release() {return stuck?kIOReturnBusy:kIOReturnSuccess;}
    IOReturn makeWriteCombined() {return kIOReturnSuccess;}
};

struct NativeAdrenoUserClient {
    struct Entry { NativeAdrenoMemory memory; uint64_t handle,mapped,iova; uint32_t token; bool mapped_state,used,unreleasable; };
    struct Queue {uint32_t id; bool active;};
    Entry *entries_=nullptr;
    size_t entry_count_=0, optional_miss_bytes_=0;
    unsigned optional_skips_=0;
    uint64_t next_handle_=1,window_start_=0,window_bytes_=0,window_peak_=0;
    unsigned queue_base_=0,input_bits_=0,output_bits_=0;
    bool open_=false,scoped_=false,used_=false;
    Peer *vm_=nullptr,*submit_=nullptr,*ring_=nullptr,*timer_=nullptr,*status_=nullptr,*info_=nullptr;
    Queue queues_[NativeAdrenoAbiMaxQueues]{};
    ~NativeAdrenoUserClient(){delete[] entries_;}
    Entry *free() {return entries_ && !entries_[0].used?entries_:nullptr;}
    unsigned liveObjects() const {return entries_ && entries_[0].used;}
    bool ownRangeOutstanding() const {return false;}
    void clear(Entry &e){e.used=false;}
    IOReturn open(uint32_t,Peer *,Peer *,Peer *,uint32_t,uint32_t);
    IOReturn close();
    IOReturn allocBoInner(const NativeAdrenoAbiBoAlloc *,NativeAdrenoAbiBoAllocReply *);
};
#include "bo_client.inc"

static void request(NativeAdrenoUserClient &client, size_t bytes, bool required,
                    std::initializer_list<bool> modes, IOReturn wanted=kIOReturnSuccess) {
    NativeAdrenoAbiBoAlloc input{bytes,12,required};
    NativeAdrenoAbiBoAllocReply reply{UINT64_MAX};
    NativeAdrenoMemory::requests.clear();
    assert(client.allocBoInner(&input,&reply)==wanted);
    assert(NativeAdrenoMemory::requests==std::vector<bool>(modes));
    assert((reply.handle!=0)==(wanted==kIOReturnSuccess));
    if(reply.handle) {assert(client.entries_[0].memory.release()==0);client.clear(client.entries_[0]);}
}

int main() {
    using M=NativeAdrenoMemory;
    constexpr size_t big=1u<<20, threshold=4u<<20, frame=16u<<20;
    Peer p;
    NativeAdrenoUserClient a,b;
    auto open=[&](NativeAdrenoUserClient &c){assert(c.open(NativeAdrenoAbiVersion,&p,&p,&p,40,40)==0);};
    open(a);open(b);
    request(a,threshold-4096,false,{true,false}); // retain small-run backoff
    request(a,threshold,false,{false});
    request(b,frame,false,{false});              // no previous miss required
    for(unsigned i=0;i<48;++i)request(a,frame,false,{false});
    assert(a.optional_skips_==16);               // no small-run probe consumed
    M::pool_hit=true;
    request(a,frame,false,{false});              // reserved pool remains first
    assert(M::pool_hits==1);
    M::pool_hits=0; M::pool_hit=false;
    M::fail_pages=true;
    request(a,frame,false,{false,true},kIOReturnNoMemory);
    M::fail_run=false;
    request(a,frame,false,{false,true});          // recover if normal backing fails
    request(a,frame,true,{true});                // contiguous remains mandatory
    M::fail_pages=false; M::fail_run=true;
    request(a,frame,true,{true},kIOReturnNoMemory);
    assert(a.close()==0);open(a);
    request(a,big,false,{true,false});
    request(b,big,false,{true,false}); // pressure is per client, not global
    M::fail_run=false;
    request(a,big/2,false,{true});    // smaller optional request still probes
    request(a,big,true,{true});      // explicit request cannot use scattered backing
    request(a,4096,false,{false});
    M::pool_hit=true;
    request(a,big,false,{false});     // even a deferred request takes free pool space
    assert(M::pool_hits==1);
    M::pool_hit=false;
    for(unsigned i=1;i<16;++i)request(a,big*2,false,{false});
    request(a,big,false,{true});      // bounded reprobe
    M::fail_run=true;
    request(a,big,false,{true,false});
    M::fail_pages=true; M::fail_run=false;
    request(a,big,false,{false,true});  // if scattered fails, keep the contiguous fallback
    M::fail_run=true;
    request(a,big,true,{true},kIOReturnNoMemory);
    M::fail_pages=false;
    assert(a.close()==0);open(a);
    request(a,big,false,{true,false});  // a reopened client forgets the prior miss
    M::reserved=false;
    request(a,frame,false,{true,false});
    request(a,big,false,{true,false});
    request(a,big,false,{true,false});  // no reserved pool retains donor ordering
    M::reserved=true; M::poison=true;
    request(b,big,true,{true},kIOReturnNoMemory);
    assert(b.entries_[0].used && b.entries_[0].unreleasable && b.entries_[0].memory.quarantined());
    M::fail_pages=true;
    request(a,frame,false,{false},kIOReturnNoMemory);
    assert(a.entries_[0].used && a.entries_[0].unreleasable && a.entries_[0].memory.quarantined());
    puts("PASS large pool overflow, optional contiguous backoff, pool reuse, fallback order, bounded retry, reopen and quarantine");
}
