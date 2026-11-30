// SPDX-License-Identifier: BSD-2-Clause-Patent
#pragma once
#include "MyronGpuPolicy.h"

// XNU's usable VM size is finalized before the GPU is published. This limit
// is shared by all clients. Pages are allocated on demand and returned on BO
// release. The pool reservation and the heap exposed to each app are separate.
extern "C" uint64_t max_mem;
static inline uint32_t myron_gpu_shared_overflow_bytes()
{
    const uint32_t base = MYRON_GPU_OVERFLOW_BYTES;
    return max_mem >= (UINT64_C(4) << 30) ? 2u * base : base;
}
