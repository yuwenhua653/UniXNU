"""Board-local fixes to the pinned IOKit frontend; the wire ABI is unchanged."""


def patch(text, replace):
    text = replace(text, '#include <kern/thread.h>',
                   '#include <kern/thread.h>\n#include <kern/task.h>')
    text = replace(text, '    bool live_=false;', '''    bool live_=false;
    // Under g.lock. Descriptor teardown must run outside that lock, but no
    // call may recycle its BO/token or acquire another view in that interval.
    bool view_teardown_=false;
    IOReturn view_error_=kIOReturnSuccess;
    task_t mailbox_task_=nullptr;
    void lockCore() {
        IOLockLock(g.lock);
        while(view_teardown_)IOLockSleep(g.lock,&view_teardown_,THREAD_UNINT);
    }
    void finishViewTeardown() {
        IOLockLock(g.lock);view_teardown_=false;
        IOLockWakeup(g.lock,&view_teardown_,false);IOLockUnlock(g.lock);
    }''')
    text = replace(text,
        '    IOReturn run(uint32_t method,const void *input,size_t input_size,void *output,size_t output_size);',
        '    IOReturn run(uint32_t method,const void *input,size_t input_size,void *output,size_t output_size,task_t importTask=nullptr);')
    text = replace(text, '    void setHandoffOnly()', '''    void setMailboxTask(task_t task) {task_reference(task);mailbox_task_=task;}
    void setHandoffOnly()''')
    text = replace(text, 'valid?runCore(owner,method,input,in_size,output,out_size):kIOReturnBadArgument',
                   'valid?owner->run(method,input,in_size,output,out_size,owner->mailbox_task_):kIOReturnBadArgument')
    text = replace(text,
        '        while(removeMappingForDescriptor(view))native_adreno_metal_diag.forced_unmaps=native_adreno_metal_diag.forced_unmaps+1;',
        '''        while(IOMemoryMap *mapping=removeMappingForDescriptor(view)) {
            // removeMappingForDescriptor returns a retained map. Explicitly
            // revoke it even when another reference still holds the object.
            const IOReturn status=mapping->unmap();
            mapping->release();
            if(status) {
                IOLockLock(g.lock);
                if(!view_error_)view_error_=status;
                IOLockUnlock(g.lock);
            } else native_adreno_metal_diag.forced_unmaps=native_adreno_metal_diag.forced_unmaps+1;
        }''')
    text = replace(text, '    dropViews(0);\n    IOLockLock(g.lock);', '''    lockCore();
    view_teardown_=true;
    IOLockUnlock(g.lock);
    dropViews(0);
    IOLockLock(g.lock);''')
    text = replace(text, '''    IOReturn status=kIOReturnSuccess;
    AGXDeviceUserClient *mailbox=nullptr;''', '''    IOReturn status=view_error_;
    AGXDeviceUserClient *mailbox=nullptr;''')
    text = replace(text, '''    if(live_) {
        const uint64_t peak''', '''    if(live_ && !status) {
        const uint64_t peak''')
    text = replace(text, '    if(mailbox)mailbox->release();', '''    finishViewTeardown();
    if(mailbox)mailbox->release();''')
    text = replace(text, '    IOUserClient::free();', '''    if(mailbox_task_) {task_deallocate(mailbox_task_);mailbox_task_=nullptr;}
    IOUserClient::free();''')
    text = replace(text, '    IOLockLock(g.lock);\n    if(!views_)views_=IONewZero(View,MaxViews);', '''    lockCore();
    if(!live_ || view_error_) {
        const IOReturn status=view_error_?view_error_:kIOReturnNotReady;
        IOLockUnlock(g.lock);return status;
    }
    if(!views_)views_=IONewZero(View,MaxViews);''')
    # Both the immediate and polling dispatch must respect the teardown gap.
    old = 'IOLockLock(g.lock);\n            status=connection->live_?connection->core_->dispatch'
    text = replace(text, old, 'connection->lockCore();\n            status=connection->live_?connection->core_->dispatch')
    text = replace(text, 'IOLockLock(g.lock);\n        status=connection->live_?connection->core_->dispatch',
                   'connection->lockCore();\n        status=connection->live_?connection->core_->dispatch')
    text = text.replace('status=connection->live_?connection->core_->dispatch',
                        'status=connection->view_error_?connection->view_error_:connection->live_?connection->core_->dispatch')
    text = replace(text, 'method==NativeAdrenoMethodWaitFence && connection->live_ && input',
                   'method==NativeAdrenoMethodWaitFence && input')
    text = replace(text,
        'IOReturn AGXDeviceUserClient::run(uint32_t method,const void *input,size_t input_size,void *output,size_t output_size)',
        'IOReturn AGXDeviceUserClient::run(uint32_t method,const void *input,size_t input_size,void *output,size_t output_size,task_t importTask)')
    start = text.index('    if(method==NativeAdrenoMethodBoCpuUnmap && input')
    end = text.index('    if(method==NativeAdrenoMethodBoImport)', start)
    text = text[:start] + '''    if(method==NativeAdrenoMethodBoCpuUnmap) {
        if(!input || input_size!=sizeof(NativeAdrenoAbiBoCpuUnmap) || output_size)
            return kIOReturnBadArgument;
        NativeAdrenoAbiBoCpuUnmap request{};
        memcpy(&request,input,sizeof(request));
        lockCore();
        // Validate handle, token, reserved fields and lease before side effects.
        const IOReturn status=view_error_?view_error_:live_?
            core_->cpuUnmap(&request):kIOReturnNotReady;
        const bool drain=!status && !core_->mappingLeases(request.token);
        if(drain)view_teardown_=true;
        else if(!status)native_adreno_view_kept=native_adreno_view_kept+1;
        IOLockUnlock(g.lock);
        if(drain) {
            dropViews(request.token);
            finishViewTeardown();
        }
        IOLockLock(g.lock);
        const IOReturn result=view_error_?view_error_:status;
        IOLockUnlock(g.lock);
        return result;
    }
''' + text[end:]
    text = replace(text, 'IOLockLock(g.lock);\n        const IOReturn status=live_?core_->importBo(&request,current_task(),&reply)',
                   'lockCore();\n        const IOReturn status=view_error_?view_error_:live_?core_->importBo(&request,importTask?importTask:current_task(),&reply)')
    # Only an admitted connection owns the task used by the kernel mailbox
    # worker. Direct calls continue to import the calling task's address range.
    text = replace(text, '    unsigned attach_state=0;',
                   '    connection->setMailboxTask(owningTask);\n    unsigned attach_state=0;')
    text = replace(text, '    native_adreno_metal_diag.attach_status=attach_state;', '''    native_adreno_metal_diag.attach_status=attach_state;
    if(attach_state!=1) {connection->release();return kIOReturnNotAttached;}
    auto discard=[&]() {connection->stop(provider);connection->detach(provider);connection->release();};''')
    text = replace(text, '''    if(type!=NativeAdrenoPluginOpenType) {
        connection->release();''', '''    if(type!=NativeAdrenoPluginOpenType) {
        discard();''')
    text = replace(text, '''    if(refusal) {
        connection->release();''', '''    if(refusal) {
        discard();''')
    text = patch_views(text, replace)
    text = patch_single_range(text, replace)
    return patch_poll(text, replace)


def patch_views(text, replace):
    # User mappings pass through three distinct stages: method 13, creation
    # of a descriptor and finally IOKit's createMappingInTask. We only see
    # the first two. A cache hit can be a lookup for an unmap, not a new map.
    text = replace(text, 'struct NativeAdrenoClientRecord native_adreno_client_log[8];',
                   '''struct NativeAdrenoClientRecord native_adreno_client_log[8];
struct MyronViewStats {uint32_t cpu,created,reused,failed,last,bytes,spans,ms;};
static MyronViewStats myron_gpu_view_log[8];
static uint32_t myron_gpu_failure_ms[4],myron_gpu_short_polls[2];''')
    text = replace(text, '    char name_[20]{};', '''    char name_[20]{};
    MyronViewStats *view_stats_=nullptr;  // same lifetime as the static owner row, under g.lock''')
    text = replace(text, 'if(NativeAdrenoClientRecord *record=clientRecord(name_))record->slot=slot;',
                   '''if(NativeAdrenoClientRecord *record=clientRecord(name_)) {
                record->slot=slot;
                if(!kernel)view_stats_=&myron_gpu_view_log[record-native_adreno_client_log];
            }''')
    text = replace(text, '        if(method==NativeAdrenoMethodBoMap && !status',
                   '''        if(method==NativeAdrenoMethodBoCpuMap && !status && connection->view_stats_)
            ++connection->view_stats_->cpu;
        if(method==NativeAdrenoMethodBoMap && !status''')
    text = replace(text, '''    lockCore();
    if(!live_ || view_error_) {''', '''    lockCore();
    auto noteView=[&](IOReturn result,NativeAdrenoMemory *bo) {
        if(!view_stats_)return;
        if(result) {++view_stats_->failed;view_stats_->last=uint32_t(result);}
        else ++view_stats_->created;
        view_stats_->bytes=bo?uint32_t(bo->bytes()):0;
        view_stats_->spans=bo?uint32_t(bo->spanCount()):0;
        view_stats_->ms=g.clock.now_us?uint32_t(g.clock.now_us(g.clock.cookie)/1000):0;
    };
    if(!live_ || view_error_) {''')
    text = replace(text, '''        const IOReturn status=view_error_?view_error_:kIOReturnNotReady;
        IOLockUnlock(g.lock);return status;''', '''        const IOReturn status=view_error_?view_error_:kIOReturnNotReady;
        noteView(status,nullptr);
        IOLockUnlock(g.lock);return status;''')
    text = replace(text, '    if(!views_) {IOLockUnlock(g.lock);return kIOReturnNoMemory;}',
                   '    if(!views_) {noteView(kIOReturnNoMemory,nullptr);IOLockUnlock(g.lock);return kIOReturnNoMemory;}')
    text = replace(text, '        native_adreno_view_diag[2]=native_adreno_view_diag[2]+1;',
                   '''        if(view_stats_)++view_stats_->reused;
        native_adreno_view_diag[2]=native_adreno_view_diag[2]+1;''')
    text = replace(text, '''    IOLockUnlock(g.lock);
    if(status){native_adreno_view_diag[3]''', '''    noteView(status,backing);
    IOLockUnlock(g.lock);
    if(status){native_adreno_view_diag[3]''')
    text = replace(text, 'if(!strncmp(entry.name,who,sizeof entry.name)) {line=entry.text;break;}',
                   '''if(!strncmp(entry.name,who,sizeof entry.name)) {
                            const uint32_t ms=g.clock.now_us?uint32_t(g.clock.now_us(g.clock.cookie)/1000):0;
                            __atomic_store_n(&myron_gpu_failure_ms[&entry-native_adreno_client_text],ms,__ATOMIC_RELAXED);
                            line=entry.text;break;
                        }''')
    return text


def patch_single_range(text, replace):
    # The physical one-span case is the common path for an early pool BO.
    # XNU withAddressRange uses one stack range, with the same descriptor
    # type, cache policy and ownership rules as withAddressRanges.
    text = replace(text, '''            IOAddressRange *ranges=IONewData(IOAddressRange,count);
            if(!ranges)status=kIOReturnNoMemory;
            else {
                for(size_t i=0;i<count;++i)ranges[i]={backing->spans()[i].physical,backing->spans()[i].bytes};
                IOMemoryDescriptor *descriptor=IOMemoryDescriptor::withAddressRanges(ranges,(UInt32)count,
                    static_cast<IOOptionBits>(kIODirectionInOut)|static_cast<IOOptionBits>(kIOMemoryTypePhysical64),nullptr);
                IODeleteData(ranges,IOAddressRange,count);''', '''            IOAddressRange *ranges=nullptr;
            if(count!=1)ranges=IONewData(IOAddressRange,count);
            if(count!=1 && !ranges)status=kIOReturnNoMemory;
            else {
                const IOOptionBits flags=static_cast<IOOptionBits>(kIODirectionInOut)|static_cast<IOOptionBits>(kIOMemoryTypePhysical64);
                IOMemoryDescriptor *descriptor=nullptr;
                if(count==1) {
                    const auto &span=backing->spans()[0];
                    descriptor=IOMemoryDescriptor::withAddressRange(span.physical,span.bytes,flags,nullptr);
                } else {
                    for(size_t i=0;i<count;++i)ranges[i]={backing->spans()[i].physical,backing->spans()[i].bytes};
                    descriptor=IOMemoryDescriptor::withAddressRanges(ranges,(UInt32)count,flags,nullptr);
                    IODeleteData(ranges,IOAddressRange,count);
                }''')
    return text


def patch_poll(text, replace):
    # Only the userspace WaitFence loop releases the GPU gate between polls.
    # Leave the boot and in-lock waits on their original board callbacks.
    text = replace(text, '''        uint64_t waited=0;
        for(;;) {''', '''        uint64_t waited=0;
        bool triedEarly=false,checkEarly=false;
        for(;;) {''')
    text = replace(text, '''            if(status!=kIOReturnTimeout || waited>=timeout_us)break;
            native_adreno_wait_outer[2]=native_adreno_wait_outer[2]+1;
            if(!g.clock.idle || g.clock.idle(g.clock.cookie))break;''', '''            if(checkEarly && status==kIOReturnSuccess)
                __atomic_fetch_add(&myron_gpu_short_polls[1],1u,__ATOMIC_RELAXED);
            checkEarly=false;
            if(status!=kIOReturnTimeout || waited>=timeout_us || !g.clock.idle)break;
            native_adreno_wait_outer[2]=native_adreno_wait_outer[2]+1;
            const uint64_t left=timeout_us-waited;
            // One short recheck outside the gate, bounded by the remaining
            // budget. All later pauses use the original sleep callback.
            if(!triedEarly) {
                triedEarly=true;checkEarly=true;
                __atomic_fetch_add(&myron_gpu_short_polls[0],1u,__ATOMIC_RELAXED);
                IODelay(left<100?unsigned(left):100u);
            } else if(g.clock.idle(g.clock.cookie))break;''')
    return text
