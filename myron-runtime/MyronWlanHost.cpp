// SPDX-License-Identifier: BSD-2-Clause-Patent
// WCN7860 host services for the 24A446 kernel. The Wi-Fi thread is the
// sole allocator. Mappings outlive all device queues, also after a fault.
#include <IOKit/IOLib.h>
#include <IOKit/IOBufferMemoryDescriptor.h>
#include <IOKit/IODeviceMemory.h>
#include <IOKit/IOPlatformExpert.h>
#include <IOKit/IOService.h>
#include <libkern/c++/OSData.h>
#include <libkern/c++/OSMetaClass.h>
#include <libkern/c++/OSSymbol.h>
#include <libkern/libkern.h>
#include <kern/thread.h>
#include <mach/kmod.h>
#include <pexpert/pexpert.h>
#include <sys/errno.h>

extern "C" {
extern kmod_info_t g_kernel_kmod_info;
extern volatile uint32_t myron_gpu_complete;
kern_return_t OSKextLoadKextWithIdentifier(const char *);
void myron_wlan_classes(void);
void myron_wlan_worker(void *, wait_result_t);
int myron_wlan_firmware_init(void);
void myron_wlan_firmware_release(void);
int myron_wlan_state_init(void);
void myron_wlan_progress(unsigned phase, int error, unsigned state, unsigned bss);
}

namespace {
struct Dma {
    IOBufferMemoryDescriptor *object;
    uintptr_t base;
    size_t bytes;
};
static Dma dma[324];
static IOMemoryMap *windows[18];
static IOLock *locks[4];
static unsigned allocated, mapped, once;
static uint64_t wlanSample;
static size_t held;
static constexpr size_t limit = 256u << 20;
static bool validMac(const unsigned char *m) {
    return m && !(m[0]&1) && (m[0]|m[1]|m[2]|m[3]|m[4]|m[5]);
}
static bool registered(const char *name) {
    const OSSymbol *sym=OSSymbol::withCString(name);
    if (!sym) return true;
    bool exists=OSMetaClass::getMetaClassWithName(sym)!=nullptr;
    sym->release();
    return exists;
}
}
extern "C" void *myron_wlan_zalloc(size_t bytes) {
    return bytes && bytes <= 256*1024 ? IOMallocZero(bytes) : nullptr;
}
extern "C" void myron_wlan_free(void *ptr,size_t bytes) {
    if (ptr) IOFree(ptr,bytes);
}
extern "C" void myron_wlan_lock(unsigned channel) { IOLockLock(locks[channel]); }
extern "C" void myron_wlan_unlock(unsigned channel) { IOLockUnlock(locks[channel]); }

extern "C" uintptr_t myron_wlan_map(uint64_t pa, size_t bytes) {
    if (!pa || !bytes || bytes>0x200000 || mapped>=18) return 0;
    const uint64_t aligned=pa & ~uint64_t(4095);
    const size_t delta=size_t(pa-aligned);
    const size_t extent=(bytes+delta+4095)&~size_t(4095);
    if (aligned>UINT64_MAX-extent) return 0;
    IODeviceMemory *range=IODeviceMemory::withRange(aligned,extent);
    if (!range) return 0;
    IOMemoryMap *map=range->map(kIOMapAnywhere|kIOMapInhibitCache);
    range->release();
    if (!map) return 0;
    const auto base=uintptr_t(map->getVirtualAddress());
    if (!base || map->getLength()<bytes+delta) { map->release();return 0; }
    windows[mapped++]=map;
    return base+delta;
}

extern "C" uintptr_t myron_wlan_dma(size_t bytes, uint64_t *contiguous) {
    if (!bytes || (bytes&4095) || bytes>limit-held || allocated>=324) return 0;
    IOOptionBits flags=static_cast<IOOptionBits>(kIODirectionInOut) |
        static_cast<IOOptionBits>(kIOMemoryMapperNone) |
        static_cast<IOOptionBits>(kIOMapWriteCombineCache);
    if (contiguous) flags|=static_cast<IOOptionBits>(kIOMemoryPhysicallyContiguous);
    auto *obj=IOBufferMemoryDescriptor::inTaskWithOptions(kernel_task,flags,bytes,4096);
    if (!obj) return 0;
    if (obj->prepare()!=kIOReturnSuccess) { obj->release();return 0; }
    uintptr_t base=reinterpret_cast<uintptr_t>(obj->getBytesNoCopy());
    IOByteCount span=0;
    uint64_t pa=obj->getPhysicalSegment(0,&span,kIOMemoryMapperNone);
    bool ok=base && !(base&4095) && pa && !(pa&4095) && obj->getLength()==bytes;
    if (ok && contiguous) {
        IOByteCount last=0;
        uint64_t end=obj->getPhysicalSegment(bytes-4096,&last,kIOMemoryMapperNone);
        ok=span>=bytes && last>=4096 && end==pa+bytes-4096;
    }
    if (!ok) { (void)obj->complete();obj->release();return 0; }
    bzero(reinterpret_cast<void *>(base),bytes);
    __asm__ volatile("dsb sy" ::: "memory");
    dma[allocated++]={obj,base,bytes};
    held+=bytes;
    if (contiguous) *contiguous=pa;
    return base;
}
extern "C" uint64_t myron_wlan_page(uintptr_t va) {
    // Only the most recent DMA object can be mapped into the radio domain.
    if (!allocated || (va&4095)) return 0;
    const Dma &d=dma[allocated-1];
    if (va<d.base || va-d.base>=d.bytes) return 0;
    IOByteCount span=0;
    uint64_t pa=d.object->getPhysicalSegment(va-d.base,&span,kIOMemoryMapperNone);
    return span>=4096 && !(pa&4095) ? pa : 0;
}

// The donor already carries IONetworkingFamily. The two service classes
// below describe the real BSD endpoint; they never publish a second stack.
class IO80211Controller : public IOService {
    OSDeclareDefaultStructors(IO80211Controller)
};
class IO80211Interface : public IOService {
    OSDeclareDefaultStructors(IO80211Interface)
};
OSDefineMetaClassAndStructors(IO80211Controller,IOService)
OSDefineMetaClassAndStructors(IO80211Interface,IOService)

extern "C" int peach_wlan_publish(const char *name,const unsigned char *mac) {
    if (!name || strcmp(name,"en0") || !validMac(mac)) return EINVAL;
    IOService *parent=IOService::getPlatform();
    if (!parent) return ENODEV;
    auto *ctl=new IO80211Controller;
    auto *iface=new IO80211Interface;
    int rc=ENOMEM;
    if (ctl && iface && ctl->init() && iface->init()) {
        ctl->setName("MyronWCN7860");
        iface->setName("MyronWLAN");
        const bool properties=ctl->setProperty("IOBuiltin",true) &&
            iface->setProperty("IOInterfaceName",name) &&
            iface->setProperty("BSD Name",name) &&
            iface->setProperty("IOInterfaceNamePrefix","en") &&
            iface->setProperty("IOInterfaceType",6ULL,32) &&
            iface->setProperty("IOInterfaceUnit",0ULL,32) &&
            iface->setProperty("IOBuiltin",true) &&
            iface->setProperty("IOPrimaryInterface",true) &&
            iface->setProperty("IO80211InterfaceRole","Infrastructure");
        OSData *addr=properties ? OSData::withBytes(mac,6) : nullptr;
        if (addr) {
            bool ready=ctl->setProperty("IOMACAddress",addr) && iface->setProperty("IOMACAddress",addr);
            addr->release();
            rc=EIO;
            if (ready && ctl->attach(parent)) {
                if (ctl->start(parent)) {
                    if (iface->attach(ctl)) {
                        if (iface->start(ctl)) {
                            ctl->registerService();
                            iface->registerService();
                            rc=0;
                        } else iface->detach(ctl);
                    }
                    if (rc) ctl->stop(parent);
                }
                if (rc) ctl->detach(parent);
            }
        }
    }
    if (iface) iface->release();
    if (ctl) ctl->release();
    return rc;
}

static int prepareRadio() {
    // Do not contend for RPMh votes while GPU, UFS and input are starting.
    for (unsigned i=0;i<240 && !__atomic_load_n(&myron_gpu_complete,__ATOMIC_ACQUIRE);i++)
        IOSleep(500);
    if (!__atomic_load_n(&myron_gpu_complete,__ATOMIC_ACQUIRE)) return ETIMEDOUT;
    IOSleep(3000);
    myron_wlan_progress(101,0,0,0);
    int err=myron_wlan_firmware_init();
    if (err) return err;
    myron_wlan_progress(102,0,0,0);
    for (IOLock *&lock : locks) {
        lock=IOLockAlloc();
        if (!lock) return ENOMEM;
    }
    if (OSKextLoadKextWithIdentifier("com.apple.iokit.IONetworkingFamily")!=KERN_SUCCESS)
        return ENODEV;
    void *handle=OSMetaClass::preModLoad(g_kernel_kmod_info.name);
    if (!handle) return EBUSY;
    // XNU panics on duplicate metaclasses on iOS. Check while the
    // registration lock is held and close even an empty registration.
    const bool conflict=registered("IO80211Controller") || registered("IO80211Interface");
    if (!conflict) myron_wlan_classes();
    if (OSMetaClass::postModLoad(handle)!=KERN_SUCCESS) return ENODEV;
    if (conflict) return EEXIST;
    return myron_wlan_state_init();
}
static void bringup(void *,wait_result_t result) {
    myron_wlan_progress(100,0,0,0);
    const int err=prepareRadio();
    if (err) {
        // No callbacks or device memory exist until the worker starts.
        for (IOLock *&lock : locks) {
            if (lock) IOLockFree(lock);
            lock=nullptr;
        }
        myron_wlan_firmware_release();
        myron_wlan_progress(unsigned(__atomic_load_n(&wlanSample,__ATOMIC_ACQUIRE)&255),err,0,0);
        thread_terminate(current_thread());
        return;
    }
    myron_wlan_worker(nullptr,result);
}
extern "C" void myron_wlan_start(void) {
    unsigned on=1;
    if (PE_parse_boot_argn("myron-wlan",&on,sizeof(on)) && on!=1) return;
    if (__atomic_exchange_n(&once,1u,__ATOMIC_ACQ_REL)) return;
    thread_t t;
    if (kernel_thread_start(bringup,nullptr,&t)==KERN_SUCCESS) thread_deallocate(t);
    else myron_wlan_progress(103,EAGAIN,0,0);
}

// Publish only numeric counters. This also works before the worker has published
// an en0. Pack a complete sample in one store to avoid mixing recovery epochs.
extern "C" void myron_wlan_progress(unsigned phase,int error,unsigned state,unsigned count) {
    const uint64_t v=(phase&255u)|((state&255u)<<8)|((count&65535u)<<16)|
                     (static_cast<uint64_t>(static_cast<uint32_t>(error))<<32);
    __atomic_store_n(&wlanSample,v,__ATOMIC_RELEASE);
}
// Aggregate only. Preserve the last management failure even when wifid
// immediately polls for power, capabilities or the next scan result.
static uint32_t ioctlGets, ioctlSets, ioctlScans, ioctlJoins, eventErrors;
static uint64_t lastFailure;
extern "C" void myron_wlan_ioctl(unsigned setter,int type,int error) {
    __atomic_fetch_add(setter ? &ioctlSets : &ioctlGets,1u,__ATOMIC_RELAXED);
    if (!setter) return;
    if (type==10 || type==86) __atomic_fetch_add(&ioctlScans,1u,__ATOMIC_RELAXED);
    if (type==20) __atomic_fetch_add(&ioctlJoins,1u,__ATOMIC_RELAXED);
    if (error && (type==10 || type==86 || type==19 || type==20 || type==22 || type==29)) {
        const uint64_t v=(uint64_t(uint32_t(error))<<32)|uint32_t(type);
        __atomic_store_n(&lastFailure,v,__ATOMIC_RELAXED);
    }
}
extern "C" void myron_wlan_event_error(void) {
    __atomic_fetch_add(&eventErrors,1u,__ATOMIC_RELAXED);
}
extern "C" size_t myron_wlan_report(char *out,size_t length) {
    if (!out || length<2) return 0;
    uint64_t s=__atomic_load_n(&wlanSample,__ATOMIC_ACQUIRE);
    int n=snprintf(out,length,"wcn7860 phase=%u err=%d state=%u bss=%u\n",
                   unsigned(s&255),int(int32_t(s>>32)),unsigned((s>>8)&255),unsigned((s>>16)&65535));
    if (n<=0 || size_t(n)>=length) return 0;
    const uint64_t f=__atomic_load_n(&lastFailure,__ATOMIC_RELAXED);
    int m=snprintf(out+n,length-size_t(n),
                   "wcnctl get=%u set=%u scan=%u join=%u fail=%u err=%d kevfail=%u\n",
                   __atomic_load_n(&ioctlGets,__ATOMIC_RELAXED),
                   __atomic_load_n(&ioctlSets,__ATOMIC_RELAXED),
                   __atomic_load_n(&ioctlScans,__ATOMIC_RELAXED),
                   __atomic_load_n(&ioctlJoins,__ATOMIC_RELAXED),unsigned(uint32_t(f)),int(int32_t(f>>32)),
                   __atomic_load_n(&eventErrors,__ATOMIC_RELAXED));
    if (m>0 && size_t(m)<length-size_t(n)) return size_t(n)+size_t(m);
    out[n]=0;
    return size_t(n);
}
