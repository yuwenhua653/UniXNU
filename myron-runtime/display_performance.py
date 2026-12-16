"""Use write-combined GOP pixel memory and retain bounded copy observations."""

def apply(board, replace):
    display=board/'display'
    p=display/'NativeLegacyDisplay.cpp'
    replace(p,'extern "C" void native_legacy_copy_timing_observed(uint64_t ticks,uint64_t bytes);',
        'extern "C" void native_legacy_copy_timing_observed(uint64_t ticks,uint64_t bytes);\n'
        'extern "C" void myron_display_mapping_observed(unsigned);\n'
        'extern "C" void myron_display_copy_path_observed(unsigned);')
    # Only the already validated GOP pixel range. MDP registers keep their
    # original device mapping; this does not enable cached write-back scanout.
    replace(p,'        IOMemoryMap *mapping=provider->mapDeviceMemoryWithIndex(0,kIOMapInhibitCache);',
        '''        unsigned scanoutMode=kIOMapWriteCombineCache;
        IOMemoryMap *mapping=provider->mapDeviceMemoryWithIndex(0,scanoutMode);
        if(!mapping) {
            scanoutMode=kIOMapInhibitCache;
            mapping=provider->mapDeviceMemoryWithIndex(0,scanoutMode);
        }
        myron_display_mapping_observed(mapping?scanoutMode:0);
'''.rstrip())
    replace(p,'            if(!native_legacy_fill_pixels(',
        '            myron_display_copy_path_observed(0);\n'
        '            uint64_t copyStart;__asm__ volatile("isb\\n\\tmrs %0, cntpct_el0":"=r"(copyStart));\n'
        '            if(!native_legacy_fill_pixels(')
    replace(p,'            shadowValid=false;\n            transferred=true;',
        '            {uint64_t copyEnd;__asm__ volatile("isb\\n\\tmrs %0, cntpct_el0":"=r"(copyEnd));native_legacy_copy_timing_observed(copyEnd-copyStart,blankLength);}\n'
        '            shadowValid=false;\n            transferred=true;')
    replace(p,'            myron_present_rect(',
        '            myron_display_copy_path_observed(1);\n'
        '            uint64_t copyStart;__asm__ volatile("isb\\n\\tmrs %0, cntpct_el0":"=r"(copyStart));\n'
        '            myron_present_rect(')
    replace(p,'            map->release();shadowValid=false;transferred=true;',
        '            {uint64_t copyEnd;__asm__ volatile("isb\\n\\tmrs %0, cntpct_el0":"=r"(copyEnd));native_legacy_copy_timing_observed(copyEnd-copyStart,length);}\n'
        '            map->release();shadowValid=false;transferred=true;')
    replace(p,'            if(!convertHalfRows(',
        '            myron_display_copy_path_observed(2);\n            if(!convertHalfRows(')
    replace(p,'        uint64_t stored=UINT64_MAX;',
        '        myron_display_copy_path_observed(3);\n        uint64_t stored=UINT64_MAX;')
    p=display/'MyronDisplayProbe.cpp'
    replace(p,'static uint32_t refreshHz,refreshNotifications,refreshIdlePolls;',
        '''static uint32_t refreshHz,refreshNotifications,refreshIdlePolls;
static uint32_t scanoutMapRequest,copySamples,copyPaths[4];
static uint64_t copyLastTicks,copyMaxTicks,copyTotalTicks,copyTotalBytes,copyCounterHz;''')
    replace(p,'    for(unsigned i=0;i<sizeof(firstOpens)',
        '''    if(used<cap-1) {
        n=snprintf(out+used,cap-used,
            "display_copy map_request=%u samples=%u ticks=%llu max_ticks=%llu total_ticks=%llu hz=%llu bytes=%llu paths=%u/%u/%u/%u\\n",
            scanoutMapRequest,copySamples,(unsigned long long)copyLastTicks,(unsigned long long)copyMaxTicks,
            (unsigned long long)copyTotalTicks,(unsigned long long)copyCounterHz,(unsigned long long)copyTotalBytes,
            copyPaths[0],copyPaths[1],copyPaths[2],copyPaths[3]);
        if(n>0)used+=(size_t)n<cap-used?(size_t)n:cap-used-1;
    }
    for(unsigned i=0;i<sizeof(firstOpens)''')
    replace(p,'extern "C" void native_legacy_copy_timing_observed(uint64_t,uint64_t) {}',
        '''extern "C" void myron_display_mapping_observed(unsigned mode) {scanoutMapRequest=mode;}
extern "C" void myron_display_copy_path_observed(unsigned path) {if(path<4)++copyPaths[path];}
extern "C" void native_legacy_copy_timing_observed(uint64_t ticks,uint64_t bytes) {
    uint64_t hz;__asm__ volatile("mrs %0, cntfrq_el0":"=r"(hz));
    copyCounterHz=hz;copyLastTicks=ticks;if(ticks>copyMaxTicks)copyMaxTicks=ticks;
    copyTotalTicks+=ticks;copyTotalBytes+=bytes;++copySamples;
}''')


def apply_swap_activity(board,replace):
    """Touch only the final staged display once all board overrides are in place."""
    display=board/'display'
    p=display/'NativeLegacyDisplay.cpp'
    # These are diagnostic reads only. The real producer gate remains in kickOnce.
    replace(p,'        if(!native_legacy_ring) {',
            '        if(native_gpu_trace_enabled() && !native_legacy_ring) {')
    replace(p,'        if(!native_legacy_ring_cap)return;\n','')
    replace(p,'        uint32_t submitted=0,retired=0;uint32_t outstanding=0;',
            '        if(!native_legacy_ring_cap)return;\n'
            '        uint32_t submitted=0,retired=0;uint32_t outstanding=0;')
    replace(p,'        noteSurface(surface,memory);',
            '        if(native_gpu_trace_enabled())noteSurface(surface,memory);')
    replace(p,'        if(half) {\n            // Every 32nd half-float frame:',
            '        if(half && native_gpu_trace_enabled()) {\n            // Every 32nd half-float frame:')
    replace(p,'extern "C" void myron_display_fence_poll(unsigned delayUs);',
            'extern "C" void myron_display_fence_poll(unsigned delayUs,unsigned reason);\n'
            'extern "C" void myron_display_frame(unsigned,uint64_t,uint64_t);')
    # Reuse the query made for this timer. In MyronGpuFenceProvider.h detail[2]
    # is 2 if the lock was unavailable. Neither that nor another unknown result
    # is evidence of pending GPU work, and neither may unblock presentation.
    replace(p,'        myron_display_fence_poll(delayUs);',
            '        myron_display_fence_poll(delayUs,known?0u:(detail[2]==2?1u:2u));')
    # Count only decisions on the normal path. A poll-only hit must still
    # return through the head validation in kickSwapQueue.
    replace(p,'            if(pollOnly)return true;',
            '            if(pollOnly)return true;\n'
            '            if(detail[2]==4)myron_display_fence_poll(0,3);')
    transport=display/'test_display_transport.py'
    replace(transport,'static bool present=false,known=false;',
            'static bool present=false,known=false,busy=false;')
    replace(transport,'d[0]=d[1]=d[2]=0;return known;',
            'd[0]=d[1]=0;d[2]=busy?2:0;return known;')
    replace(transport,'static void myron_display_fence_poll(unsigned us){observedDelay=us;}',
            'static void myron_display_fence_poll(unsigned us,unsigned reason){\n'
            '    assert(reason==(known?0u:(busy?1u:2u)));observedDelay=us;\n}')
    replace(transport,'    known=false;timer.fenceTick();assert(!timer.kicks && !timer.presented);',
            '    known=false;busy=true;timer.fenceTick();assert(!timer.kicks && !timer.presented);busy=false;')
    replace(p,'            native_legacy_frame_observed(1,0,0,0,0,0);',
            '            myron_display_frame(0,nowUs(),sinceValidated(request));\n'
            '            native_legacy_frame_observed(1,0,0,0,0,0);')
    replace(p,'            shadowValid=false;OSSafeReleaseNULL(source);transferred=true;countFormat(9);',
            '            // Sample the already synchronized, bounded source before releasing its mapping.\n'
            '            const bool dark=myron_half_dark_grid(reinterpret_cast<const void *>(source->getVirtualAddress()),\n'
            '                source->getLength(),sourceStride,width,height,halfTable());\n'
            '            myron_display_frame(dark?2:3,nowUs(),sinceValidated(request));\n'
            '            shadowValid=false;OSSafeReleaseNULL(source);transferred=true;countFormat(9);')
    replace(p,'            map->release();shadowValid=false;transferred=true;',
            '            myron_display_frame(1,nowUs(),sinceValidated(request));\n'
            '            map->release();shadowValid=false;transferred=true;')
    replace(p,'        OSSafeReleaseNULL(source);transferred=true;countFormat(8);',
            '        myron_display_frame(1,nowUs(),sinceValidated(request));\n'
            '        OSSafeReleaseNULL(source);transferred=true;countFormat(8);')
    p=display/'MyronDisplayProbe.cpp'
    replace(p,'static uint32_t shortFencePolls, mediumFencePolls, longFencePolls;',
            'static uint32_t shortFencePolls, mediumFencePolls, longFencePolls;\n'
            'static uint32_t pendingPolls, lockMissPolls, otherPolls, provenReady;\n'
            'static uint32_t darkFrames, darkReturns, blankReturns, lateCopies, maxAgeUs;\n'
            'static uint32_t lastDarkMs, lastBlankMs, maxAgeAtMs;\n'
            'static uint32_t firstLitMs, presentN[2], slow50[2], darkUs, blankUs;\n'
            'extern volatile uint32_t native_legacy_direct[14];')
    replace(p,'    for(unsigned i=0;i<sizeof(firstOpens)',r"""    if(used<cap-1) {
        n=snprintf(out+used,cap-used,
            "display_frames dark_grid=%u dark_return=%u blank_return=%u age_ge_17ms=%u max_age_us=%u fence_ge_8ms=%u max_fence_us=%u"
            " dark_ms=%u blank_ms=%u max_age_at_ms=%u\n"
            "display_poll_reason pending=%u lock_miss=%u unknown=%u bo_ready=%u\n"
            "display_lag first_lit_ms=%u n60=%u slow50_60=%u n_after=%u slow50_after=%u dark_us=%u blank_us=%u\n",
            __atomic_load_n(&darkFrames,__ATOMIC_RELAXED),__atomic_load_n(&darkReturns,__ATOMIC_RELAXED),
            __atomic_load_n(&blankReturns,__ATOMIC_RELAXED),__atomic_load_n(&lateCopies,__ATOMIC_RELAXED),
            __atomic_load_n(&maxAgeUs,__ATOMIC_RELAXED),native_legacy_direct[13],native_legacy_direct[11],
            __atomic_load_n(&lastDarkMs,__ATOMIC_RELAXED),__atomic_load_n(&lastBlankMs,__ATOMIC_RELAXED),
            __atomic_load_n(&maxAgeAtMs,__ATOMIC_RELAXED),
            __atomic_load_n(&pendingPolls,__ATOMIC_RELAXED),__atomic_load_n(&lockMissPolls,__ATOMIC_RELAXED),
            __atomic_load_n(&otherPolls,__ATOMIC_RELAXED),__atomic_load_n(&provenReady,__ATOMIC_RELAXED),
            __atomic_load_n(&firstLitMs,__ATOMIC_RELAXED),
            __atomic_load_n(&presentN[0],__ATOMIC_RELAXED),__atomic_load_n(&slow50[0],__ATOMIC_RELAXED),
            __atomic_load_n(&presentN[1],__ATOMIC_RELAXED),__atomic_load_n(&slow50[1],__ATOMIC_RELAXED),
            __atomic_load_n(&darkUs,__ATOMIC_RELAXED),__atomic_load_n(&blankUs,__ATOMIC_RELAXED));
        if(n>0)used+=(size_t)n<cap-used?(size_t)n:cap-used-1;
    }
    for(unsigned i=0;i<sizeof(firstOpens)""")
    replace(p,'extern "C" void myron_display_fence_poll(unsigned delayUs) {',r"""// Runs only on the display work loop after a successful GOP store. Counters
// measure short returns to a lit grid, never suppress a black or lock frame.
// 0 explicit blank, 1 unmeasured format, 2 dark half grid, 3 lit half grid.
extern "C" void myron_display_frame(unsigned kind,uint64_t now,uint64_t age) {
    static unsigned previous=1, pending=1;
    static uint64_t start,firstLit;
    static bool seenLit;
    // Anchor the first minute to the first measured lit grid. A zero age
    // can mean there was no validation timestamp, so omit it in both windows.
    if(!seenLit && kind==3) {
        firstLit=now;seenLit=true;
        __atomic_store_n(&firstLitMs,static_cast<uint32_t>(now/1000),__ATOMIC_RELAXED);
    }
    if(seenLit && now>=firstLit && kind!=0 && age!=0) {
        const unsigned w=now-firstLit>=60000000ULL?1U:0U;
        __atomic_fetch_add(&presentN[w],1U,__ATOMIC_RELAXED);
        if(age>=50000)__atomic_fetch_add(&slow50[w],1U,__ATOMIC_RELAXED);
    }
    if(age>=17000)__atomic_fetch_add(&lateCopies,1,__ATOMIC_RELAXED);
    if(age>__atomic_load_n(&maxAgeUs,__ATOMIC_RELAXED)) {
        __atomic_store_n(&maxAgeAtMs,static_cast<uint32_t>(now/1000),__ATOMIC_RELAXED);
        __atomic_store_n(&maxAgeUs,age>UINT32_MAX?UINT32_MAX:static_cast<uint32_t>(age),__ATOMIC_RELAXED);
    }
    if(kind==2)__atomic_fetch_add(&darkFrames,1,__ATOMIC_RELAXED);
    if(kind==0 || kind==2) {
        if(previous==3){pending=kind;start=now;}
        else if(pending==2 && kind==0)pending=0;
    } else {
        if(kind==3 && pending!=1 && now>=start && now-start<=100000) {
            __atomic_store_n(pending==0?&blankUs:&darkUs,static_cast<uint32_t>(now-start),__ATOMIC_RELAXED);
            __atomic_store_n(pending==0?&lastBlankMs:&lastDarkMs,static_cast<uint32_t>(start/1000),__ATOMIC_RELAXED);
            __atomic_fetch_add(pending==0?&blankReturns:&darkReturns,1,__ATOMIC_RELAXED);
        }
        pending=1;
    }
    previous=kind;
}
extern "C" void myron_display_fence_poll(unsigned delayUs,unsigned reason) {
    if(reason==3){__atomic_fetch_add(&provenReady,1u,__ATOMIC_RELAXED);return;}
    __atomic_fetch_add(reason==0?&pendingPolls:reason==1?&lockMissPolls:&otherPolls,1u,__ATOMIC_RELAXED);""")
