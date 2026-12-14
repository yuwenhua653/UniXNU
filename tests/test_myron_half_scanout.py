#!/usr/bin/env python3
"""Compare actual generated presenter against the donor, with guarded buffers."""
import argparse,os,subprocess,tempfile
from pathlib import Path
p=argparse.ArgumentParser();p.add_argument('--device',type=Path,required=True)
p.add_argument('--cxx',default='c++');p.add_argument('--benchmark',action='store_true')
p.add_argument('--target-cc',help='Clang for independent arm64e integer-only compilation')
a=p.parse_args();display=(a.device/'display').resolve()
text=(display/'NativeLegacyDisplay.cpp').read_text()
start=text.index('static uint8_t *halfTable() {');end=text.index('\n#if defined(NATIVE_LEGACY_MACOS)',start)
actual=text[start:end]
assert 'myron_half_rows(' in actual and 'memset(made+32768,0,32768)' in actual
fixture=r'''
#include <cassert>
#include <chrono>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <vector>
#include "NativeHalfCodes.h"
#include "MyronHalfScanout.h"
static unsigned mode;
static void *IOMalloc(size_t n){return calloc(n,1);}
static void IOFree(void *p,size_t){free(p);}
static bool PE_parse_boot_argn(const char *,void *p,int){*(unsigned *)p=mode;return true;}
ACTUAL
#include "MyronHalfScanoutReference.inc"
static void compare(unsigned width,unsigned height,unsigned extra,unsigned offset) {
    size_t ss=size_t(width)*8+extra*8,ds=size_t(width)*4+extra*4;
    std::vector<uint64_t> source((ss*height+31)/8),expected((ds*height+63)/8),got(expected.size());
    for(size_t i=0;i<source.size();++i) {
        uint64_t r=i&65535,g=(i*31+12345)&65535,b=(i*157+65432)&65535;
        source[i]=r|(g<<16)|(b<<32)|((i&65535)<<48);
    }
    memset(expected.data(),0x5a,expected.size()*8);memset(got.data(),0x5a,got.size()*8);
    unsigned char *ref=(unsigned char *)expected.data()+offset,*out=(unsigned char *)got.data()+offset;
    assert(referenceHalfRows(ref,ds*height,ds,source.data(),ss*height,ss,width,height));
    assert(convertHalfRows(out,ds*height,ds,source.data(),ss*height,ss,width,height));
    assert(got==expected);
    auto saved=got;
    size_t minimum=(height-1)*ds+width*4;
    assert(!convertHalfRows(out,minimum-1,ds,source.data(),ss*height,ss,width,height));
    assert(!convertHalfRows(out,ds*height,ds,source.data(),(height-1)*ss+width*8-1,ss,width,height));
    assert(!convertHalfRows(out,ds*height,UINT64_MAX-3,source.data(),ss*height,ss,width,3));
    assert(got==saved);
}
// Mix solid runs, alpha-only changes, and individual RGB changes on rows
// whose probe pairs are either equal or different. Guard row padding too.
static void compare_ui_rows(unsigned width,unsigned offset) {
    constexpr unsigned height=8;
    const unsigned ss=width+3,ds=width+4;
    std::vector<uint64_t> input(ss*height);
    std::vector<uint32_t> expected(ds*height+4,0xabababab),got(expected);
    for(unsigned y=0;y<height;++y)for(unsigned x=0;x<width;++x) {
        uint64_t rgb=UINT64_C(0x380034003c00);
        if((y&1) || (x/4)%3==2)rgb^=uint64_t((17*x+y)&0x3ff)<<((x%3)*16);
        if(!(y&1) && (x==width/4 || x==width/4+1 || x==width-2-width/4 || x==width-1-width/4))
            rgb=UINT64_C(0x380034003c00);
        input[y*ss+x]=rgb|(uint64_t((x*997+y)&65535)<<48);
    }
    assert(referenceHalfRows(expected.data()+offset,ds*height*4,ds*4,input.data(),ss*height*8,ss*8,width,height));
    assert(convertHalfRows(got.data()+offset,ds*height*4,ds*4,input.data(),ss*height*8,ss*8,width,height));
    assert(got==expected);
}
// Vary source byte alignment, alternate destination alignment across rows,
// and end exactly at the last visible pixel, including four-to-two-to-one tails.
static void compare_cursor_tails(unsigned width,unsigned skew,unsigned offset,bool flat) {
    constexpr unsigned height=3;
    const size_t ss=width*8+3,ds=width*4+(width%2?8:4);
    const size_t sl=ss*(height-1)+width*8,dl=ds*(height-1)+width*4;
    std::vector<uint8_t> input(skew+sl,0x96);
    std::vector<uint32_t> expected(offset+dl/4,0xabcdef01),got(expected);
    for(unsigned y=0;y<height;++y)for(unsigned x=0;x<width;++x) {
        uint64_t p=uint64_t(x+width*y+1)*0x9e3779b97f4a7c15ULL;
        if(flat && (x+3<width || x==width/4 || x==width/4+1 ||
                    x==width-2-width/4 || x==width-1-width/4))
            p=(p&0xffff000000000000ULL)|0x380034003c00ULL;
        memcpy(input.data()+skew+ss*y+x*8,&p,8);
        assert(referenceHalfRows(&expected[offset+ds/4*y+x],4,4,&p,8,8,1,1));
    }
    assert(convertHalfRows(got.data()+offset,dl,ds,input.data()+skew,sl,ss,width,height));
    assert(got==expected);
}
int main(int argc,char **argv) {
    mode=unsigned(atoi(argv[1]));(void)argc;
    for(unsigned width:{15,16,17,31,32,33,1200})for(unsigned offset:{0,1})compare_ui_rows(width,offset);
    for(unsigned w:{16,17,18,19,30,31,32,33,34,35,1199,1200,1201})
        for(unsigned skew=0;skew<8;++skew)for(unsigned offset:{0,1})for(bool flat:{false,true})
            compare_cursor_tails(w,skew,offset,flat);
    compare(65536,1,0,0);compare(65536,1,0,4);
    for(unsigned w:{1,2,3,7,31,1200})for(unsigned pad:{0,1,4})for(unsigned offset:{0,4})compare(w,5,pad,offset);
    uint64_t source=0;uint32_t out=0x12345678;
    assert(!convertHalfRows(&out,4,4,&source,8,8,0,1));
    assert(!convertHalfRows(&out,4,4,&source,8,8,1,0));
    assert(!convertHalfRows(nullptr,4,4,&source,8,8,1,1));
    assert(!convertHalfRows(&out,4,4,nullptr,8,8,1,1));
    assert(out==0x12345678);
    // Unaligned source uses bounded loads; odd pixel tails never write padding.
    unsigned char unaligned[24]={};uint32_t pixels[3]={0,0,0x12345678};
    assert(convertHalfRows(pixels,8,8,unaligned+1,16,16,2,1));
    assert(pixels[0]==0xff000000&&pixels[1]==0xff000000&&pixels[2]==0x12345678);
#ifdef BENCHMARK
    const unsigned w=1200,h=2608;std::vector<uint64_t> in(size_t(w)*h,0x3c00380034003000ULL);
    std::vector<uint32_t> dst(size_t(w)*h);
    for(unsigned pass=0;pass<4;++pass) {
        auto start=std::chrono::steady_clock::now();
        for(unsigned n=0;n<20;++n) {
            if(pass&1)assert(convertHalfRows(dst.data(),dst.size()*4,w*4,in.data(),in.size()*8,w*8,w,h));
            else assert(referenceHalfRows(dst.data(),dst.size()*4,w*4,in.data(),in.size()*8,w*8,w,h));
        }
        auto us=std::chrono::duration_cast<std::chrono::microseconds>(std::chrono::steady_clock::now()-start).count();
        printf("HOST RAM benchmark %s %.3f ms/frame (not phone GOP)\n",pass&1?"paired":"donor",us/20000.0);
    }
#endif
    puts("PASS all 65536 channel patterns, both alignments, odd/padded rows, unaligned input, overflow and no-write refusal");
}
'''.replace('ACTUAL',actual)
with tempfile.TemporaryDirectory() as tmp:
    src=Path(tmp)/'test.cpp';exe=Path(tmp)/'test';src.write_text(fixture)
    flags=['-O2','-DBENCHMARK'] if a.benchmark else ['-fsanitize=address,undefined','-fno-sanitize-recover=all']
    subprocess.run([a.cxx,'-std=c++17','-Wall','-Wextra','-Werror',*flags,'-I',str(display),str(src),'-o',str(exe)],check=True)
    for mode in (1,2):subprocess.run([str(exe),str(mode)],check=True,env=dict(os.environ,ASAN_OPTIONS='detect_leaks=0'))
    if a.target_cc:
        cross=Path(tmp)/'cross.cpp';asm=Path(tmp)/'cross.s'
        cross.write_text('#include "MyronHalfScanout.h"\nextern "C" bool probe(volatile void *d,uint64_t dl,uint64_t ds,const void *s,uint64_t sl,uint64_t ss,uint32_t w,uint32_t h,const uint8_t *t){return myron_half_rows(d,dl,ds,s,sl,ss,w,h,t);}\n')
        resource=subprocess.check_output([a.target_cc,'-print-resource-dir'],text=True).strip()
        sysroot=Path(tmp)/'sysroot';sysroot.mkdir()
        subprocess.run([a.target_cc,'-target','arm64e-apple-ios27.0','-std=c++17','-O2','-ffreestanding','-mkernel',
            '-mgeneral-regs-only','-nostdinc','-isysroot',str(sysroot),'-isystem',str(Path(resource)/'include'),
            '-Wall','-Wextra','-Werror','-I',str(display),'-S',str(cross),'-o',str(asm)],check=True)
        import re
        code=asm.read_text()
        assert not re.search(r'\b(?:v\d+\.|[qdshb]\d+\b)',code)
        assert not re.search(r'\bbl\s+_?memcpy\b',code)
        print('PASS arm64e kernel compilation: general registers only, inline pixel loads')
