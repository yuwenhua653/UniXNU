// SPDX-License-Identifier: BSD-2-Clause-Patent
// Integer-only RGhA -> opaque BGRA for the already validated GOP pixel map.
// No SIMD/FPU state, MMIO registers, producer fences or swap ownership here.
#ifndef MYRON_HALF_SCANOUT_H
#define MYRON_HALF_SCANOUT_H
#include <stdint.h>

static inline uint32_t myron_half_pixel(uint64_t p,const uint8_t *table) {
    return 0xff000000u | (uint32_t(table[uint16_t(p)])<<16) |
           (uint32_t(table[uint16_t(p>>16)])<<8) | table[uint16_t(p>>32)];
}
static inline uint64_t myron_half_load(const uint8_t *p) {
    uint64_t value;__builtin_memcpy(&value,p,sizeof(value));return value;
}
static inline bool myron_half_rows(volatile void *dst,uint64_t dstLength,uint64_t dstStride,
                                  const void *src,uint64_t srcLength,uint64_t srcStride,
                                  uint32_t width,uint32_t height,const uint8_t *table) {
    const uint64_t dstRow=uint64_t(width)*4,srcRow=uint64_t(width)*8;
    if(!dst || !src || !table || !width || !height ||
       (uintptr_t(dst)&3) || (dstStride&3) || dstStride<dstRow || srcStride<srcRow ||
       dstRow>dstLength || srcRow>srcLength ||
       uint64_t(height-1)>(dstLength-dstRow)/dstStride ||
       uint64_t(height-1)>(srcLength-srcRow)/srcStride)return false;
    for(uint32_t y=0;y<height;++y) {
        const uint8_t *in=static_cast<const uint8_t *>(src)+srcStride*y;
        volatile uint8_t *row=static_cast<volatile uint8_t *>(dst)+dstStride*y;
        uint32_t x=0;
        // Two adjacent pixels per naturally aligned 64-bit store. The mapping
        // is GOP RAM (write-combined or device fallback), never panel registers.
        if(!(uintptr_t(row)&7)) {
            volatile uint64_t *out=reinterpret_cast<volatile uint64_t *>(row);
            for(;width-x>=2;x+=2) {
                uint64_t lo=myron_half_pixel(myron_half_load(in+uint64_t(x)*8),table);
                uint64_t hi=myron_half_pixel(myron_half_load(in+uint64_t(x+1)*8),table);
                out[x/2]=lo|(hi<<32);
            }
        }
        volatile uint32_t *out=reinterpret_cast<volatile uint32_t *>(row);
        for(;x<width;++x)out[x]=myron_half_pixel(myron_half_load(in+uint64_t(x)*8),table);
    }
    return true;
}
#endif
