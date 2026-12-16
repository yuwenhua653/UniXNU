// SPDX-License-Identifier: BSD-2-Clause-Patent
// Appended to NativeAdrenoPublish.cpp; use its submission lock, never poll MMIO.
#include "MyronGpuRuntime.h"
extern "C" {
extern volatile uint32_t native_adreno_pool_stats[8];
extern volatile uint32_t native_adreno_client_stats[NativeAdrenoMaxClients+1][6];
extern volatile uint32_t native_adreno_method_stats[20][4];
extern volatile uint64_t native_adreno_wait_outer[4];
extern volatile uint32_t myron_gpu_overflow_stats[4];
}
extern "C" void myron_gpu_runtime(MyronGpuRuntime *out)
{
    if(!out)return;
    *out={};
    if(!g.lock || !IOLockTryLock(g.lock))return;
    out->available=1;
    // Counters are observational; some callers update them outside this lock.
    out->opens=__atomic_load_n(&native_adreno_metal_diag.opens,__ATOMIC_RELAXED);
    out->calls=__atomic_load_n(&native_adreno_metal_diag.calls,__ATOMIC_RELAXED);
    out->selector=__atomic_load_n(&native_adreno_metal_diag.last_selector,__ATOMIC_RELAXED);
    out->status=__atomic_load_n(&native_adreno_metal_diag.last_status,__ATOMIC_RELAXED);
    out->mailbox=__atomic_load_n(&native_adreno_metal_diag.mb_calls,__ATOMIC_RELAXED);
    out->inflight=__atomic_load_n(&native_adreno_metal_diag.inflight,__ATOMIC_RELAXED);
    for(unsigned i=0;i<8;++i)out->pool[i]=__atomic_load_n(&native_adreno_pool_stats[i],__ATOMIC_RELAXED);
    static_assert(sizeof(out->clients)==sizeof(native_adreno_client_stats),"per-slot diagnostics");
    for(unsigned i=0;i<NativeAdrenoMaxClients+1;++i)for(unsigned j=0;j<6;++j)
        out->clients[i][j]=__atomic_load_n(&native_adreno_client_stats[i][j],__ATOMIC_RELAXED);
    for(unsigned i=0;i<20;++i)for(unsigned j=0;j<4;++j)
        out->methods[i][j]=__atomic_load_n(&native_adreno_method_stats[i][j],__ATOMIC_RELAXED);
    for(unsigned i=0;i<4;++i)out->waits[i]=__atomic_load_n(&native_adreno_wait_outer[i],__ATOMIC_RELAXED);
    for(unsigned i=0;i<4;++i)out->overflow[i]=__atomic_load_n(&myron_gpu_overflow_stats[i],__ATOMIC_RELAXED);
    static_assert(sizeof(out->owners)==MyronGeneralCount*sizeof(native_adreno_client_log[0]),"client diagnostic layout");
    static_assert(sizeof(out->failures)==sizeof(native_adreno_client_text),"failure diagnostic layout");
    static_assert(sizeof(out->views)==MyronGeneralCount*sizeof(myron_gpu_view_log[0]),"view diagnostic layout");
    static_assert(sizeof(out->renderers)/sizeof(out->renderers[0])==MyronRendererCount,"renderer layout");
    auto narrow=[](unsigned n){return uint8_t(n>255?255:n);};
    for(unsigned i=0;i<MyronRendererCount;++i) {
        const auto &c=native_adreno_client_log[MyronGeneralCount+i];
        const auto &v=myron_gpu_view_log[MyronGeneralCount+i];
        const auto &m=myron_mounts[i];
        out->renderers[i]={narrow(c.opens),narrow(c.refused),narrow(m.retry),narrow(m.full),
                           narrow(m.core),narrow(m.scope),v.query,v.info,narrow(v.cpu)};
    }
    memcpy(out->views,myron_gpu_view_log,sizeof(out->views));
    for(unsigned i=0;i<2;++i)out->short_polls[i]=__atomic_load_n(&myron_gpu_short_polls[i],__ATOMIC_RELAXED);
    memcpy(out->owners,native_adreno_client_log,sizeof(out->owners));
    if(!__atomic_exchange_n(&myron_report_busy,1u,__ATOMIC_ACQUIRE)) {
        memcpy(out->failures,native_adreno_client_text,sizeof(out->failures));
        memcpy(out->failure_ms,myron_gpu_failure_ms,sizeof(out->failure_ms));
        __atomic_store_n(&myron_report_busy,0u,__ATOMIC_RELEASE);
    }
    if(g.ring){
        out->submitted=g.ring->lastSubmitted();out->retired=g.ring->completedFence();
        out->poisoned=g.ring->poisoned();
    }
    IOLockUnlock(g.lock);
}
