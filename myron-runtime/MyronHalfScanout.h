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
static constexpr uint64_t myron_half_rgb_mask = 0x0000ffffffffffffULL;
static inline bool myron_half_flat_pair(const uint8_t *in) {
    return !((myron_half_load(in)^myron_half_load(in+8)) & myron_half_rgb_mask);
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
            // Probe two separated pairs to choose a loop for this row. Detailed
            // rows retain the original branch-free conversion. Every output
            // pixel is still derived from the current, fully fenced input.
            if(width>=16 && myron_half_flat_pair(in+uint64_t(width/4)*8) &&
               myron_half_flat_pair(in+uint64_t(width-2-width/4)*8)) {
                // A run may span several groups. The RGB key cannot equal the
                // initial sentinel since it uses only the low 48 bits.
                uint64_t previousRGB=~uint64_t(0), previousPair=0;
                for(;width-x>=4;x+=4) {
                    const uint8_t *group=in+uint64_t(x)*8;
                    const uint64_t a=myron_half_load(group);
                    const uint64_t b=myron_half_load(group+8);
                    const uint64_t c=myron_half_load(group+16);
                    const uint64_t d=myron_half_load(group+24);
                    // Alpha is forced opaque. A solid four-pixel run needs only
                    // one RGB conversion even if its source alpha varies.
                    if(!(((a^b)|(a^c)|(a^d)) & myron_half_rgb_mask)) {
                        const uint64_t rgb=a & myron_half_rgb_mask;
                        if(rgb!=previousRGB) {
                            const uint64_t pixel=myron_half_pixel(a,table);
                            previousPair=pixel|(pixel<<32);
                            previousRGB=rgb;
                        }
                        out[x/2]=previousPair;
                        out[x/2+1]=previousPair;
                    } else {
                        out[x/2]=uint64_t(myron_half_pixel(a,table))|(uint64_t(myron_half_pixel(b,table))<<32);
                        out[x/2+1]=uint64_t(myron_half_pixel(c,table))|(uint64_t(myron_half_pixel(d,table))<<32);
                    }
                }
            }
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
