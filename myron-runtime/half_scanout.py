"""Reduce full-screen half-float presentation work without changing its colors."""
from pathlib import Path
import shutil

def apply(board,replace):
    display=board/'display'
    shutil.copyfile(Path(__file__).with_name('MyronHalfScanout.h'),display/'MyronHalfScanout.h')
    p=display/'NativeLegacyDisplay.cpp'
    text=p.read_text();begin=text.index('static bool convertHalfRows(')
    end=text.index('\n#if defined(NATIVE_LEGACY_MACOS)',begin)
    old=text[begin:end]
    # The donor implementation remains available as an independent test oracle.
    (display/'MyronHalfScanoutReference.inc').write_text(old.replace('convertHalfRows','referenceHalfRows'))
    replace(p,old,'''static bool convertHalfRows(volatile void *dst,uint64_t dstLength,uint64_t dstStride,const void *src,uint64_t srcLength,uint64_t srcStride,
                            uint32_t width,uint32_t height) {
    return myron_half_rows(dst,dstLength,dstStride,src,srcLength,srcStride,width,height,halfTable());
}''')
    replace(p,'static uint8_t *halfTable() {','#include "MyronHalfScanout.h"\nstatic uint8_t *halfTable() {')
    replace(p,'IOMalloc(32768)','IOMalloc(65536)')
    replace(p,'    if(!__sync_bool_compare_and_swap(&table,(uint8_t *)nullptr,made))IOFree(made,32768);',
        '    // Negative values (including negative NaNs/infinity) remain black.\n'
        '    memset(made+32768,0,32768);\n'
        '    if(!__sync_bool_compare_and_swap(&table,(uint8_t *)nullptr,made))IOFree(made,65536);')
    replace(p,'// One byte per positive half bit pattern (32768); negative values and NaNs give 0, values of 1.0 and above 255.',
        '// One byte per half bit pattern (65536), including the zero negative half.\n'
        '// Same donor thresholds/NaN behavior; direct lookup removes three sign branches per pixel.')
