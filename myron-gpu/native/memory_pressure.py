"""Allow a bounded, reclaimable overflow after the early BO pool fills."""
def patch(text, replace):
    text = replace(text, '#include "NativeAdrenoMemory.h"',
        '#include "NativeAdrenoMemory.h"\n#include <mach/vm_param.h>\n#include "MyronGpuSharedMemory.h"')
    text = replace(text, 'extern "C" {volatile uint32_t native_adreno_pool_stats[8];}',
        'extern "C" {volatile uint32_t native_adreno_pool_stats[8];\n'
        'volatile uint32_t myron_gpu_overflow_stats[4];} // bytes, peak bytes, grants, refusals')
    text = replace(text, '    IOOptionBits options=static_cast<IOOptionBits>(kIODirectionInOut)', '''    // All callers serialize allocation/release under the resource gate. Keep
    // the early pool, but allow a finite amount of ordinary wired backing when
    // it fills. Unlike the pool, overflow pages return to VM on BO release.
    // Charge after descriptor creation and before prepare, so failed cleanup
    // and quarantined DMA memory continue to consume the budget.
    const uint32_t overflow_limit = myron_gpu_shared_overflow_bytes(max_mem);
    if(pooled && (bytes>overflow_limit ||
        myron_gpu_overflow_stats[0]>overflow_limit-bytes)) {
        myron_gpu_overflow_stats[3]=myron_gpu_overflow_stats[3]+1;return kIOReturnNoResources;
    }
    IOOptionBits options=static_cast<IOOptionBits>(kIODirectionInOut)''')
    text = replace(text, '    if(!descriptor_)return kIOReturnNoMemory;\n    status=descriptor_->prepare();', '''    if(!descriptor_)return kIOReturnNoMemory;
    if(pooled) {
        overflow_bytes_=bytes;
        myron_gpu_overflow_stats[0]=myron_gpu_overflow_stats[0]+(uint32_t)bytes;
        if(myron_gpu_overflow_stats[0]>myron_gpu_overflow_stats[1])
            myron_gpu_overflow_stats[1]=myron_gpu_overflow_stats[0];
        myron_gpu_overflow_stats[2]=myron_gpu_overflow_stats[2]+1;
    }
    status=descriptor_->prepare();''')
    text = replace(text, '    if(status!=kIOReturnSuccess) {descriptor_->release();descriptor_=nullptr;return status;}', '''    if(status!=kIOReturnSuccess) {
        descriptor_->release();descriptor_=nullptr;
        myron_gpu_overflow_stats[0]=myron_gpu_overflow_stats[0]-(uint32_t)overflow_bytes_;overflow_bytes_=0;
        return status;
    }''')
    text = replace(text, '        descriptor_->release();descriptor_=nullptr;\n        native_adreno_trace_stage=34;', '''        descriptor_->release();descriptor_=nullptr;
        myron_gpu_overflow_stats[0]=myron_gpu_overflow_stats[0]-(uint32_t)overflow_bytes_;overflow_bytes_=0;
        native_adreno_trace_stage=34;''')
    # Preserve NativeAdrenoCpu's contiguous path. Scatter-gather imports
    # share its 64-page preemption bound across short physical segments.
    entry = 'IOReturn NativeAdrenoMemory::maintainImported(size_t offset,size_t bytes,NativeAdrenoCacheOperation op)\n{'
    text = replace(text, entry, '#include "MyronGpuCache.h"\n' + entry +
                   '\n    if(span_count_>1)return myronCacheSpans(spans_,span_count_,offset,bytes,op);')
    return text

def patch_client(source, header, replace):
    # The two publisher paths report a high-water mark relative to the
    # client's VA window. Opening a fresh window resets the raw peak to 0.
    header = replace(header, 'uint64_t windowPeak() const {return window_peak_;}',
                     'uint64_t windowPeak() const {return window_peak_>window_start_?window_peak_-window_start_:0;}')
    header = replace(header, '    uint64_t next_handle_=1;', '''    // Protected by the same resource gate as allocBoInner.
    size_t optional_miss_bytes_=0;
    unsigned optional_skips_=0;
    uint64_t next_handle_=1;''')
    source = replace(source, '    next_handle_=1;open_=true;', '''    optional_miss_bytes_=0;
    optional_skips_=0;
    next_handle_=1;open_=true;''')
    source = replace(source, '''    IOReturn status=kIOReturnUnsupported;
    const bool prefer_contiguous=request->contiguous==0 && request->bytes>=NativeAdrenoClientContiguousFirstBytes;
    if(prefer_contiguous) {
        status=entry->memory.allocate((size_t)request->bytes,output_bits_,true,(size_t)request->bytes,true);
        if(status && !entry->memory.quarantined() && entry->memory.release()==kIOReturnSuccess)status=kIOReturnUnsupported;
    }
    if(status)
        status=entry->memory.allocate((size_t)request->bytes,output_bits_,request->contiguous!=0,(size_t)request->bytes,true);''', '''    const size_t bytes=static_cast<size_t>(request->bytes);
    const bool optional=!request->contiguous && bytes>=NativeAdrenoClientContiguousFirstBytes;
    // The reserved run is checked in allocate() with either preference.
    // On pool misses a 4 MiB or larger run repeatedly cost a full XNU
    // physical-page scan on myron. Take normal wired backing first there.
    const bool reserved=optional && NativeAdrenoMemory::poolBytes()!=0;
    const bool large_overflow=reserved && bytes>=(4u<<20);
    const bool adaptive=reserved && !large_overflow;
    const bool defer=adaptive && optional_skips_ && bytes>=optional_miss_bytes_;
    if(defer)--optional_skips_;
    // Every attempt checks the reserved contiguous pool before going to XNU.
    // After memory pressure, allow ordinary backing first for a bounded
    // number of similarly sized requests. A clean failure can still use the
    // other kind of backing. Explicit contiguous BOs never change kind.
    const bool first_contiguous=request->contiguous || (optional && !large_overflow && !defer);
    IOReturn status=entry->memory.allocate(bytes,output_bits_,first_contiguous,bytes,true);
    if(status && optional && !entry->memory.quarantined() && entry->memory.release()==kIOReturnSuccess) {
        if(adaptive && !defer && status==kIOReturnNoMemory) {
            optional_miss_bytes_=bytes;
            optional_skips_=16;
        }
        status=entry->memory.allocate(bytes,output_bits_,!first_contiguous,bytes,true);
    }''')
    # The GetStatus regression compiles the exact production method with
    # -Werror. Keep reply initialization clearly outside the null check.
    source = replace(source, '''IOReturn NativeAdrenoUserClient::status(NativeAdrenoAbiStatus *reply)
{
    if(!reply)return kIOReturnBadArgument;*reply={};''',
                     '''IOReturn NativeAdrenoUserClient::status(NativeAdrenoAbiStatus *reply)
{
    if(!reply)return kIOReturnBadArgument;
    *reply={};''')
    return source, header
