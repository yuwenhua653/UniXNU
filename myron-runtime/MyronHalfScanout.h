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
static inline uint64_t myron_half_pair(uint64_t a,uint64_t b,const uint8_t *table) {
    // Build both packed pixels together, sharing a single opaque-alpha mask.
    return 0xff000000ff000000ULL |
           uint64_t(table[uint16_t(a>>32)]) | (uint64_t(table[uint16_t(a>>16)])<<8) |
           (uint64_t(table[uint16_t(a)])<<16) | (uint64_t(table[uint16_t(b>>32)])<<32) |
           (uint64_t(table[uint16_t(b>>16)])<<40) | (uint64_t(table[uint16_t(b)])<<48);
}
static inline uint64_t myron_half_load(const uint8_t *p) {
    uint64_t value;__builtin_memcpy(&value,p,sizeof(value));return value;
}
static constexpr uint64_t myron_half_rgb_mask = 0x0000ffffffffffffULL;
static inline bool myron_half_flat_pair(const uint8_t *in) {
    return !((myron_half_load(in)^myron_half_load(in+8)) & myron_half_rgb_mask);
}
// A coarse, non-identifying indicator of a dark input frame. Early exit as
// soon as one converted component reaches 8. No framebuffer reads or writes.
static inline bool myron_half_dark_grid(const void *src,uint64_t bytes,uint64_t stride,
                                        uint32_t width,uint32_t height,const uint8_t *table) {
    const uint64_t row=uint64_t(width)*8;
    if(!src || !table || !width || !height || stride<row ||
       bytes<row || uint64_t(height-1)>(bytes-row)/stride)return false;
    const auto data=static_cast<const uint8_t *>(src);
    for(unsigned y=1;y<32;y+=2) {
        const auto line=data+((uint64_t(height)*y)>>5)*stride;
        for(unsigned x=1;x<32;x+=2) {
            const auto pixel=myron_half_load(line+((uint64_t(width)*x)>>5)*8);
            if(myron_half_pixel(pixel,table)&0x00f8f8f8u)return false;
        }
    }
    return true;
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
        // Each row restarts from its own stride. Advancing two cursors lets
        // arm64e use a paired load and post-indexed store for adjacent pixels.
        uint32_t remaining=width;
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
                for(;remaining>=4;remaining-=4,in+=32) {
                    const uint64_t a=myron_half_load(in);
                    const uint64_t b=myron_half_load(in+8);
                    const uint64_t c=myron_half_load(in+16);
                    const uint64_t d=myron_half_load(in+24);
                    // Alpha is forced opaque. A solid four-pixel run needs only
                    // one RGB conversion even if its source alpha varies.
                    if(!(((a^b)|(a^c)|(a^d)) & myron_half_rgb_mask)) {
                        const uint64_t rgb=a & myron_half_rgb_mask;
                        if(rgb!=previousRGB) {
                            const uint64_t pixel=myron_half_pixel(a,table);
                            previousPair=pixel|(pixel<<32);
                            previousRGB=rgb;
                        }
                        *out++=previousPair;
                        *out++=previousPair;
                    } else {
                        *out++=myron_half_pair(a,b,table);
                        *out++=myron_half_pair(c,d,table);
                    }
                }
            }
            for(;remaining>=2;remaining-=2,in+=16) {
                *out++=myron_half_pair(myron_half_load(in),myron_half_load(in+8),table);
            }
            row=reinterpret_cast<volatile uint8_t *>(out);
        }
        volatile uint32_t *out=reinterpret_cast<volatile uint32_t *>(row);
        for(;remaining;--remaining,in+=8)*out++=myron_half_pixel(myron_half_load(in),table);
    }
    return true;
}
#endif
