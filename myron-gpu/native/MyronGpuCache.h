// SPDX-License-Identifier: MIT
// SM8850 noncoherent DMA. Batch fragmented spans as in UniXNU/Adreno740
// 60668d76, retaining this board's physical aperture and single submit lock.
#pragma once
#include <kern/cpu_data.h>
#include <kern/clock.h>
#include "NativeAdrenoMemory.h"
extern "C" vm_offset_t phystokv(uint64_t);
extern "C" uint64_t gPhysBase,gPhysSize;
extern "C" volatile uint64_t native_adreno_cache_stats[5];

// Only the cache-line operations are CPU-specific. Keep both barriers on
// the issuing CPU, including when an address fails partway through a batch.
static inline void myronCachePage(uintptr_t address,size_t line,NativeAdrenoCacheOperation op)
{
    const uintptr_t end=address+4096u;
    if(op==NativeAdrenoClean) {
        for(;address<end;address+=line)__asm__ volatile("dc cvac, %0"::"r"(address):"memory");
    } else if(op==NativeAdrenoCleanInvalidate) {
        for(;address<end;address+=line)__asm__ volatile("dc civac, %0"::"r"(address):"memory");
    } else {
        for(;address<end;address+=line)__asm__ volatile("dc ivac, %0"::"r"(address):"memory");
    }
}

// The caller holds the VM/queue lock. Spans are stable for this call.
// Never merge discontiguous pages by assuming a linear physical address.
static IOReturn myronCacheSpans(const NativeAdrenoPhysicalSpan *spans,size_t count,
                                 size_t offset,size_t bytes,NativeAdrenoCacheOperation op)
{
    if(!spans || !count || !bytes || ((offset|bytes)&4095u) || offset>SIZE_MAX-bytes ||
       op<NativeAdrenoClean || op>NativeAdrenoInvalidate)return kIOReturnBadArgument;
    const uint64_t began=mach_absolute_time();
    const size_t end=offset+bytes;
    // Reject holes, overlaps and wrap before touching any cache line.
    size_t covered=0,first=0;
    for(size_t i=0;i<count && covered<end;++i) {
        const auto &s=spans[i];
        if(s.offset!=covered || !s.physical || !s.bytes || ((s.physical|s.bytes)&4095u) ||
           s.physical>UINT64_MAX-s.bytes || s.bytes>SIZE_MAX-covered)return kIOReturnBadArgument;
        covered+=s.bytes;
        if(covered<=offset)first=i+1;
    }
    if(covered<end)return kIOReturnBadArgument;
    size_t i=first;
    while(offset<end) {
        disable_preemption();
        uint64_t ctr;
        __asm__ volatile("mrs %0, ctr_el0":"=r"(ctr));
        const size_t line=size_t(4)<<((ctr>>16)&15);
        if(line>4096u) {enable_preemption();return kIOReturnUnsupported;}
        IOReturn status=kIOReturnSuccess;
        __asm__ volatile("dsb sy":::"memory");
        for(unsigned n=0;n<64u && offset<end;++n,offset+=4096u) {
            if(offset-spans[i].offset==spans[i].bytes)++i;
            const uint64_t page=spans[i].physical+(offset-spans[i].offset);
            // As in NativeAdrenoCpu, device memory has no cacheable alias.
            if(page<gPhysBase || page-gPhysBase>=gPhysSize)continue;
            const uintptr_t alias=phystokv(page);
            if(!alias || (alias&4095u) || alias>UINTPTR_MAX-4096u) {
                status=kIOReturnUnsupported;
                break;
            }
            myronCachePage(alias,line,op);
        }
        __asm__ volatile("dsb sy":::"memory");
        enable_preemption();
        if(status)return status;
    }
    // Report one completed span walk using the original CPU counters.
    const uint64_t ticks=mach_absolute_time()-began;
    __atomic_fetch_add(&native_adreno_cache_stats[0],ticks,__ATOMIC_RELAXED);
    __atomic_fetch_add(&native_adreno_cache_stats[1],bytes,__ATOMIC_RELAXED);
    __atomic_fetch_add(&native_adreno_cache_stats[3],1,__ATOMIC_RELAXED);
    uint64_t longest=__atomic_load_n(&native_adreno_cache_stats[2],__ATOMIC_RELAXED);
    while(ticks>longest && !__atomic_compare_exchange_n(&native_adreno_cache_stats[2],&longest,
        ticks,true,__ATOMIC_RELAXED,__ATOMIC_RELAXED)) {}
    return kIOReturnSuccess;
}
