// SPDX-License-Identifier: BSD-2-Clause-Patent
// Included inside NativeAdrenoPublish.cpp: same lock as submissions.
extern "C" bool myron_gpu_query_fences(uint32_t *submitted,uint32_t *retired,uint32_t *detail)
{
    if(!submitted || !retired || !detail)return false;
    *submitted=0;*retired=0;detail[0]=detail[1]=0;detail[2]=1;
    if(!__atomic_load_n(&myron_gpu_ready,__ATOMIC_ACQUIRE))return false;
    if(!g.lock){detail[2]=2;return false;}
    if(!IOLockTryLock(g.lock)) {
        // No unlocked ring or MMIO reads. The owner clears this value before
        // leaving the allocation/map path, before any submit can enter.
        const uint32_t done=__atomic_load_n(&myron_completed_during_bo,__ATOMIC_ACQUIRE);
        if(!done){detail[2]=2;return false;}
        *submitted=done;*retired=done;
        detail[0]=static_cast<uint32_t>(NativeAdrenoRingFenceComplete);
        detail[2]=4;
        return true;
    }
    bool known=false;
    if(g.published && g.ring && !g.ring->poisoned()) {
        *submitted=g.ring->lastSubmitted();
        // Qualification already submitted real work. Zero is not completion.
        if(*submitted) {
            const auto result=g.ring->observeFence(*submitted,&g.clock,0,retired);
            detail[0]=static_cast<uint32_t>(result);
            known=result==NativeAdrenoRingFenceComplete || result==NativeAdrenoRingFenceTimeout;
        }
    }
    detail[2]=known?0:3;
    IOLockUnlock(g.lock);
    return known;
}
