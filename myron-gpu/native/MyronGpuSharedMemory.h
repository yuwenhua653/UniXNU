// SPDX-License-Identifier: BSD-2-Clause-Patent
#pragma once
#include "MyronGpuPolicy.h"

// XNU's usable VM size is finalized before the GPU is published. This limit
// is shared by all clients. Pages are allocated on demand and returned on BO
// release. The pool reservation and the heap exposed to each app are separate.
static inline uint32_t myron_gpu_shared_overflow_bytes(uint64_t usable_vm_bytes)
{
    const uint32_t base = MYRON_GPU_OVERFLOW_BYTES;
    return usable_vm_bytes >= (UINT64_C(4) << 30) ? 2u * base : base;
}

// On the 4 GiB profile shift one 64 MiB block from scattered overflow
// into the contiguous pool. Smaller systems and explicit boot overrides
// keep the original policy; no change to the signed Vulkan heap contract.
enum : unsigned { MyronLargePoolMiB = MYRON_GPU_POOL_MIB + 64u };
static inline unsigned myron_gpu_reservation_mib(uint64_t usable_vm_bytes,unsigned requested,bool overridden)
{
    if(!overridden && usable_vm_bytes>=(UINT64_C(4)<<30))return MyronLargePoolMiB;
    return myron_gpu_pool_mib(requested);
}

static inline uint32_t myron_gpu_remaining_overflow_bytes(uint64_t usable_vm_bytes,uint64_t pool_bytes)
{
    const uint64_t base=uint64_t(MYRON_GPU_POOL_MIB)<<20;
    const uint32_t limit=myron_gpu_shared_overflow_bytes(usable_vm_bytes);
    if(pool_bytes<=base)return limit;
    const uint64_t extra=pool_bytes-base;
    return extra>=limit?0u:limit-uint32_t(extra);
}
