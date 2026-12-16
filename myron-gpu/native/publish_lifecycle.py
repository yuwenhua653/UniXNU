"""Board-local fixes to the pinned IOKit frontend; the wire ABI is unchanged."""


def patch_windows(text, replace):
    return replace(text, '''/* GPU address windows inside the board's VA range (GpuPowerProbe gDeviceInfo: 0x20000000..0x80000000 of the 2 GiB aperture). Slot 0 is the
 * render server's (it held the whole 1.5 GiB alone before int-155 and used at most a few hundred MiB); slots 1 and 2 are for other Metal
 * processes. A kernel connection (the board's self-test) maps where it likes and is never scoped. */
/* Slot 0 is the render server's 1 GiB (it reached 934 MiB in int-196); the rest of the aperture is shared by three more processes (PosterBoard for the
 * wallpaper, iconservicesagent for the icons, WidgetRenderer_Default for the widgets: int-196's screen pictures showed a black wallpaper and white widget
 * boxes, none of which had a native device), 170 MiB each (page aligned). int-198: iconservicesagent reached 128 MiB into its window and then lost its
 * Metal device; whether the window is the cause is what the [gpu windows] log row decides before these sizes change. */
enum : unsigned {NativeAdrenoMaxClients=4};
static const struct {uint64_t start,bytes;} kClientWindows[NativeAdrenoMaxClients]={
    {0x20000000ull,0x40000000ull},{0x60000000ull,0x0AAA9000ull},{0x6AAA9000ull,0x0AAA9000ull},{0x75552000ull,0x0AAA9000ull}};''', '''// Myron client windows: the lower GPU context maps [0,2 GiB). Preserve
// windows 0..3. The kernel buffers occupy the low 5 MiB, GMEM is at
// 64..82 MiB; leave the first 160 MiB private. No physical allocation,
// change to the SMMU address width, or extension of the Metal wire ABI.
enum : unsigned {NativeAdrenoMaxClients=6};
static constexpr struct {uint64_t start,bytes;} kClientWindows[NativeAdrenoMaxClients]={
    {0x20000000ull,0x40000000ull},{0x60000000ull,0x0AAA9000ull},
    {0x6AAA9000ull,0x0AAA9000ull},{0x75552000ull,0x0AAA9000ull},
    {0x0A000000ull,0x0B000000ull},{0x15000000ull,0x0B000000ull}};
static constexpr bool myron_windows_valid() {
    for(unsigned i=0;i<NativeAdrenoMaxClients;++i) {
        const auto &w=kClientWindows[i];
        if(!w.bytes || ((w.bytes|w.start)&4095) || w.start<0x0A000000ull ||
           w.start>=0x80000000ull || w.bytes>0x80000000ull-w.start)return false;
        for(unsigned j=0;j<i;++j) {
            const auto &p=kClientWindows[j];
            if(w.start<p.start+p.bytes && p.start<w.start+w.bytes)return false;
        }
    }
    return true;
}
static_assert(myron_windows_valid(),"overlapping or out-of-range client windows");
// End Myron client windows''')


def patch(text, replace):
    text = patch_windows(text, replace)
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
    text = patch_renderers(text, replace)
    text = patch_status(text, replace)
    text = patch_views(text, replace)
    text = patch_single_range(text, replace)
    return patch_poll(text, replace)


def patch_renderers(text, replace):
    # Reserve accounting rows, never GPU windows. The first eight process
    # names previously filled the table before most extensions launched,
    # losing both their diagnostics and the backend's per-name open limit.
    text = replace(text, '''/* The client log row of name (created for the first eight names); null when the table is full. Under g.lock. */
static NativeAdrenoClientRecord *clientRecord(const char *name)
{
    for(auto &record:native_adreno_client_log) {
        if(!record.name[0]) {strlcpy(record.name,name,sizeof record.name);record.slot=0xff;return &record;}
        if(!strncmp(record.name,name,sizeof record.name))return &record;
    }
    return nullptr;
}''', '''// Renderer accounting (all accesses under g.lock).
static int myron_renderer(const char *name) {
    static const char *const names[]={
        "MercuryPosterExtension","AegirPoster","CollectionsPoster",
        "GradientPosterExtension","PhotosPosterProvider","SBRendererService"
    };
    static_assert(sizeof(names)/sizeof(names[0])==MyronRendererCount,"renderer count");
    // Both callers read proc_selfname into a zero-terminated char[20].
    for(unsigned i=0;i<MyronRendererCount;++i)
        if(!strncmp(name,names[i],19))return int(i);
    return -1;
}
static NativeAdrenoClientRecord *clientRecord(const char *name)
{
    int id=myron_renderer(name);
    const unsigned first=id<0?0:MyronGeneralCount+unsigned(id);
    const unsigned end=id<0?MyronGeneralCount:first+1;
    for(unsigned i=first;i<end;++i) {
        auto &record=native_adreno_client_log[i];
        if(!record.name[0]) {strlcpy(record.name,name,sizeof record.name);record.slot=0xff;return &record;}
        if(!strncmp(record.name,name,sizeof record.name))return &record;
    }
    return nullptr;
}
// Only a transient lack of auxiliary windows warrants a single recheck.
// No wait with the submission gate held. Never take the primary window.
static unsigned myron_pick_slot(bool kernel,const char *name,int id) {
    if(kernel)return g.kernel_client?unsigned(NativeAdrenoMaxClients):0u;
    if(!strncmp(name,"backboardd",20) && !g.slots[0])return 0;
    for(unsigned pass=0;;++pass) {
        for(unsigned i=1;i<NativeAdrenoMaxClients;++i)if(!g.slots[i])return i;
        if(id<0 || pass)break;
        ++myron_mounts[id].retry;
        IOLockUnlock(g.lock);
        IOSleep(2);
        IOLockLock(g.lock);
    }
    if(id>=0)++myron_mounts[id].full;
    return NativeAdrenoMaxClients;
}
// End renderer accounting''')
    text = replace(text, '''    /* The render server takes slot 0 (the large window) when free; every other process, or a second render-server connection, the next free one. */
    unsigned slot=NativeAdrenoMaxClients;
    if(kernel)slot=g.kernel_client?NativeAdrenoMaxClients:0;
    else {
        if(!strncmp(name_,"backboardd",sizeof name_) && !g.slots[0])slot=0;
        for(unsigned i=1;slot==NativeAdrenoMaxClients && i<NativeAdrenoMaxClients;++i)if(!g.slots[i])slot=i;
    }''',
                   '''    const int renderer=kernel?-1:myron_renderer(name_);
    const unsigned slot=myron_pick_slot(kernel,name_,renderer);
    // Count final outcomes separately from transient retries.''')
    text = replace(text, '    if(opened!=kIOReturnSuccess) {native_adreno_mount_fail[0]',
                   '''    if(renderer>=0 && slot<NativeAdrenoMaxClients && opened!=kIOReturnSuccess)++myron_mounts[renderer].core;
    if(opened!=kIOReturnSuccess) {native_adreno_mount_fail[0]''')
    text = replace(text, '            native_adreno_mount_fail[0]=3;',
                   '''            if(renderer>=0)++myron_mounts[renderer].scope;
            native_adreno_mount_fail[0]=3;''')
    return text


def patch_status(text, replace):
    # The board publishes one non-recoverable GPU context. A poisoned VM,
    # submit backend or ring means the same device loss, even if all three
    # report it. Count it once across every open client. No wait timeout,
    # allocation refusal or ordinary queue context switch is a suspend.
    text = replace(text, 'bool AGXDeviceUserClient::mount(bool kernel)', '''
static NativeAdrenoStatus myron_device_status{};
// A positive value exists only under g.lock during a non-submitting BO
// operation. The last hardware wait already observed this exact fence.
// Never extrapolate a completion from a busy lock or a timeout.
static uint32_t myron_completed_during_bo;
static bool myron_offer_completed_bo(uint32_t method) {
    if(method!=NativeAdrenoMethodBoAlloc && method!=NativeAdrenoMethodBoMap)return false;
    if(!g.published || !g.ring || g.ring->poisoned())return false;
    const auto target=g.ring->lastSubmitted();
    if(!target || target!=g.ring->completedFence())return false;
    __atomic_store_n(&myron_completed_during_bo,target,__ATOMIC_RELEASE);
    return true;
}
static void myron_sample_gpu_status() {
    // Called only under g.lock. No MMIO and no attempt to reset the device.
    if(!myron_device_status.faults() &&
       ((g.vm && g.vm->poisoned()) || (g.submit && g.submit->poisoned()) ||
        (g.ring && g.ring->poisoned())))myron_device_status.noteFault();
}
bool AGXDeviceUserClient::mount(bool kernel)''')
    text = replace(text, '        const IOReturn scoped=kernel?core->setScope',
                   '''        const IOReturn counter_status=core->attachStatus(&myron_device_status);
        const IOReturn scoped=counter_status?counter_status:kernel?core->setScope''')
    text = replace(text, '''        connection->lockCore();
        status=connection->view_error_?connection->view_error_:connection->live_?connection->core_->dispatch(method,input,input_size,output,output_size,&g.clock):kIOReturnNotReady;''',
                   '''        connection->lockCore();
        if(method==NativeAdrenoMethodGetStatus && connection->live_ && !connection->view_error_)
            myron_sample_gpu_status();
        const bool offered=connection->live_ && !connection->view_error_ && myron_offer_completed_bo(method);
        status=connection->view_error_?connection->view_error_:connection->live_?connection->core_->dispatch(method,input,input_size,output,output_size,&g.clock):kIOReturnNotReady;
        if(offered)__atomic_store_n(&myron_completed_during_bo,0u,__ATOMIC_RELEASE);''')
    return text


def patch_views(text, replace):
    # User mappings pass through three distinct stages: method 13, creation
    # of a descriptor and finally IOKit's createMappingInTask. We only see
    # the first two. A cache hit can be a lookup for an unmap, not a new map.
    text = replace(text, 'struct NativeAdrenoClientRecord native_adreno_client_log[8];',
                   '''static constexpr unsigned MyronGeneralCount=8, MyronRendererCount=6;
struct NativeAdrenoClientRecord native_adreno_client_log[MyronGeneralCount+MyronRendererCount];
static struct MyronMountStats {unsigned retry,full,core,scope;} myron_mounts[MyronRendererCount];
struct MyronViewStats {uint32_t cpu,created,reused,failed,last,bytes,spans,ms;uint8_t query,info;};
static MyronViewStats myron_gpu_view_log[MyronGeneralCount+MyronRendererCount];
static uint32_t myron_gpu_failure_ms[4],myron_gpu_short_polls[2];''')
    text = replace(text, '    char name_[20]{};', '''    char name_[20]{};
    MyronViewStats *view_stats_=nullptr;  // same lifetime as the static owner row, under g.lock''')
    text = replace(text, 'if(NativeAdrenoClientRecord *record=clientRecord(name_))record->slot=slot;',
                   '''if(NativeAdrenoClientRecord *record=clientRecord(name_)) {
                record->slot=slot;
                if(!kernel)view_stats_=&myron_gpu_view_log[record-native_adreno_client_log];
            }''')
    text = replace(text, '        if(method==NativeAdrenoMethodBoMap && !status',
                   '''        // Count successful replies under g.lock, by process. An open
        // alone does not imply the physical device could be enumerated.
        if(!status && connection->view_stats_) {
            auto &v=*connection->view_stats_;
            if(method==NativeAdrenoMethodQuery && v.query<255)++v.query;
            if(method==NativeAdrenoMethodGetDeviceInfo && v.info<255)++v.info;
            if(method==NativeAdrenoMethodBoCpuMap)++v.cpu;
        }
        if(method==NativeAdrenoMethodBoMap && !status''')
    text = replace(text, '''    lockCore();
    if(!live_ || view_error_) {''', '''    lockCore();
    auto noteView=[&](IOReturn result,NativeAdrenoMemory *bo) {
        if(!view_stats_)return;
        if(result) {++view_stats_->failed;view_stats_->last=uint32_t(result);}
        else {
            ++view_stats_->created;
            // Keep the last refusal's context together until the next failure.
            if(view_stats_->failed)return;
        }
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
    # Report bytes arrive as individual IOKit calls. Do not leave a process-
    # global cursor pointing at whichever client started a message last.
    # A watchdog must never wait behind a GPU submission or snapshot.
    text = replace(text, 'struct NativeAdrenoClientText native_adreno_client_text[4];',
                   '''struct NativeAdrenoClientText native_adreno_client_text[4];
static unsigned myron_report_busy;''')
    start = text.index('            /* 0x7ffe starts a line')
    end = text.index('            return kIOReturnUnsupported;', start)
    text = text[:start] + '''            /* Myron per-process stream */
            char who[20]={};
            proc_selfname(who,sizeof who);
            if(!who[0] || __atomic_exchange_n(&myron_report_busy,1u,__ATOMIC_ACQUIRE))
                return kIOReturnUnsupported;
            static char owner[2][20];
            static unsigned lengths[6];
            static bool inClient[4];
            static_assert(sizeof(native_adreno_metal_diag.report)==64 &&
                          sizeof(native_adreno_metal_diag.report2)==64 &&
                          sizeof(native_adreno_client_text[0].text)==64,"report size");
            const bool start=value==0x7fff || value==0x7ffe;
            unsigned row=6;
            if(start) {
                // Invalidate a previous shared destination before switching.
                for(auto &name:owner)if(!strncmp(name,who,sizeof name))name[0]=0;
                for(unsigned i=0;i<4;++i)
                    if(!strncmp(native_adreno_client_text[i].name,who,sizeof who))inClient[i]=false;
                if(value==0x7ffe || !strncmp(who,"backboardd",sizeof who)) {
                    row=value==0x7ffe?0:1;
                    strlcpy(owner[row],who,sizeof owner[row]);
                }
            } else {
                for(unsigned i=0;i<2;++i)if(!strncmp(owner[i],who,sizeof who))row=i;
            }
            if(row==6) {
                for(unsigned i=0;i<4;++i) {
                    auto &entry=native_adreno_client_text[i];
                    if(start && !entry.name[0])strlcpy(entry.name,who,sizeof entry.name);
                    if(strncmp(entry.name,who,sizeof entry.name))continue;
                    if(!start && !inClient[i])break;
                    inClient[i]=true;
                    row=i+2;
                    if(start)myron_gpu_failure_ms[i]=g.clock.now_us?uint32_t(g.clock.now_us(g.clock.cookie)/1000):0;
                    break;
                }
            }
            if(row<6) {
                char *line=row==0?native_adreno_metal_diag.report:
                           row==1?native_adreno_metal_diag.report2:native_adreno_client_text[row-2].text;
                unsigned &length=lengths[row];
                if(start) {memset(line,0,64);length=0;}
                else if(value<0x7100 && length<63) {line[length++]=char(value&0xff);line[length]=0;}
            }
            __atomic_store_n(&myron_report_busy,0u,__ATOMIC_RELEASE);
            /* End Myron per-process stream */
''' + text[end:]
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
