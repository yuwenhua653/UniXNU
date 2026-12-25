// SPDX-License-Identifier: MIT
// Synthetic command and memory peers. No hardware, media, or firmware inputs.
#include <cassert>
#include <initializer_list>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#if defined(__APPLE__)
#include <CommonCrypto/CommonDigest.h>
#else
#include <openssl/sha.h>
#endif
#include <RootTransportLayout.h>
#include <layout.inc>
using IOReturn=int;
using vm_offset_t=uintptr_t;
using kma_flags_t=unsigned;
enum { kIOReturnSuccess=0, kIOReturnNotReady=1, kIOReturnBadArgument=2, KMA_KOBJECT=1, KMA_DATA=2,
       VM_KERN_MEMORY_SECURITY=3, KERN_SUCCESS=0, VM_PROT_READ=1, TRUE=1, kernel_map=1 };
uint32_t myron_root_start_ready;
bool locked;
int token;
uint8_t bounce[kDmaBytes];
struct {bool ready,poisoned; int *lock; uint8_t *virt;} gHost;
struct {bool valid; uint32_t headerCrc,entriesCrc;} gStoreGeometry;
struct {uint32_t sense; uint64_t lba;} gRootDiagnostic;
unsigned chunks,hashes,live,capacities,slotReads[2];
enum Fault { None, WrongBlock, TooLarge, Duplicate, Overlap, BadPrimary, BadMirror, WrongLength,
             MediaError, BadFirst, BadAll, Split, Attention, NoModem, NoHeap, NoProtect, Poison,
             Untrusted, SameRoot, NoScratch, PoisonAtCapacity, PoisonBeforeRead };
Fault fault;

void IOLockLock(int *p) {
    assert(!locked && p==&token);
    // Simulate a transport failure in the preceding lock owner.
    if(fault==PoisonAtCapacity || (fault==PoisonBeforeRead && capacities)){
        gHost.ready=false;gHost.poisoned=true;
    }
    locked=true;
}
void IOLockUnlock(int *p) {
    assert(locked && p==&token);
    locked=false;
    // A storage request can reuse the DMA buffer immediately after unlock.
    if(!gHost.poisoned)memset(bounce,0xa5,sizeof(bounce));
}
void *IOMallocZero(size_t n) {
    assert(!locked && n<=80*1024);if(fault==NoScratch)return nullptr;
    ++live;return calloc(1,n);
}
void IOFree(void *p,size_t) {assert(!locked&&live);--live;free(p);}
int kmem_alloc(int,uintptr_t *p,size_t n,unsigned,int) {
    assert(!locked && n==7835648 && !live);if(fault==NoHeap)return 1;
    *p=reinterpret_cast<uintptr_t>(malloc(n));assert(*p);++live;return 0;
}
int vm_protect(int,uintptr_t p,size_t n,int m,int prot) {
    assert(!locked && p && n==7835648 && live==1 && m && prot==VM_PROT_READ);
    return fault==NoProtect;
}
void kmem_free(int,uintptr_t p,size_t n) {assert(!locked && p && n==7835648 && live==1);--live;free(reinterpret_cast<void *>(p));}
struct {
    int sha256(const uint8_t *p,uint32_t n,uint8_t *digest) const {
        assert(p && n && digest && !locked);++hashes;
#if defined(__APPLE__)
        return CC_SHA256(p, n, digest) != nullptr;
#else
        return SHA256(p, n, digest) != nullptr;
#endif
    }
} vr_xnu_crypto;
static IOReturn hostScsi(uint8_t,const uint8_t *,unsigned,bool,uint32_t,uint32_t,uint32_t *);
#include <read4k.inc>
#include <MyronWlanFirmware.h>

constexpr uint32_t diskLast=120000;
constexpr unsigned starts[]={2048,50000};
struct Disk {uint8_t h[4096],b[4096],entries[4*4096],mirror[4*4096];} disk[2];
static void put(uint8_t *p,uint64_t v,unsigned n=4){for(unsigned i=0;i<n;++i)p[i]=uint8_t(v>>(8*i));}
static void big(uint8_t *p,uint32_t v){for(unsigned i=0;i<4;++i)p[3-i]=uint8_t(v>>(8*i));}
static void makeDisk(unsigned index) {
    Disk &d=disk[index];memset(&d,0,sizeof(d));
    bool root=!index;
    auto entry=[&](unsigned i,unsigned start,const char *name){
        auto *p=d.entries+128*i;p[0]=1;p[16]=uint8_t(i+1);
        put(p+32,start,8);put(p+40,start+40959-(fault==WrongLength?1:0),8);
        for(unsigned j=0;name[j];++j)p[56+2*j]=uint8_t(name[j]);
    };
    if((root && fault==SameRoot)||(!root && fault!=NoModem)) {
        entry(0,starts[0],"modem_a");
        entry(1,fault==Overlap?starts[0]+1:starts[1],fault==Duplicate?"modem_a":"modem_b");
    } else entry(0,starts[0],"modemfirmware_a");
    memcpy(d.mirror,d.entries,sizeof(d.mirror));
    auto head=[&](uint8_t *h,bool backup){
        memcpy(h,"EFI PART",8);put(h+8,0x10000);put(h+12,92);put(h+24,backup?diskLast:1,8);
        put(h+32,backup?1:diskLast,8);put(h+40,6,8);put(h+48,diskLast-5,8);h[56]=17;
        put(h+72,backup?diskLast-4:2,8);put(h+80,128);put(h+84,128);
        put(h+88,rootCrc32(d.entries,sizeof(d.entries)));put(h+16,rootCrc32(h,92,true));
    };
    head(d.h,false);head(d.b,true);
    if(root)gStoreGeometry={true,le32(d.h+16),le32(d.h+88)};
    if(!root && fault==BadPrimary)d.h[24]^=1;
    if(!root && fault==BadMirror)d.mirror[99]^=2;
    if(root && fault==Untrusted)gStoreGeometry.headerCrc^=1;
}
static IOReturn hostScsi(uint8_t lun,const uint8_t *cdb,unsigned length,bool read,uint32_t bytes,uint32_t timeout,uint32_t *status){
    assert((lun==0||lun==4)&&locked&&read&&timeout==1000000);
    if(gHost.poisoned){
        assert(fault==PoisonBeforeRead && length==10 && !chunks);
        return kIOReturnNotReady;
    }
    assert(gHost.ready);
    *status=0;auto *dst=bounce+kDataOffset;
    if(length==16){
        assert(cdb[0]==0x9e && cdb[1]==0x10 && cdb[13]==32 && bytes==32);++capacities;
        if(fault==Attention&&capacities==2){*status=2;gRootDiagnostic.sense=6<<16;return kIOReturnNotReady;}
        big(dst,fault==TooLarge?1:0);big(dst+4,diskLast);big(dst+8,fault==WrongBlock?512:4096);
        return 0;
    }
    assert(length==10 && cdb[0]==0x28);
    uint64_t lba=loadBe32(cdb+2);
    unsigned n=(unsigned(cdb[7])<<8)|cdb[8];
    assert(lba==gRootDiagnostic.lba && n && n<=kDataMax/4096 && bytes==n*4096 && lba+n<=diskLast+1);
    ++chunks;
    Disk &d=disk[lun?1:0];
    if(lba==1||lba==diskLast){assert(n==1);memcpy(dst,lba==1?d.h:d.b,4096);return 0;}
    if(lba==2||lba==diskLast-4){assert(n==4);memcpy(dst,lba==2?d.entries:d.mirror,4*4096);return 0;}
    assert(lun==4 || fault==SameRoot);
    unsigned s=lba>=starts[1];
    ++slotReads[s];
    if(fault==MediaError)return 1;
    if(fault==Poison){gHost.poisoned=true;return 1;}
    unsigned i=0;
    for(const auto &f:MyronWlanFirmware::files){
        const uint64_t at=starts[s]+f.first;
        if(lba>=at&&lba+n<=at+(f.bytes+4095)/4096){
            memset(dst,0x31+i,n*4096);
            if((fault==BadFirst&&!s)||fault==BadAll||
               (fault==Split && ((!s&&i==5)||(s&&i==1))))static_cast<uint8_t *>(dst)[0]^=1;
            return 0;
        }
        ++i;
    }
    assert(false);return 1;
}
void setup(Fault f){
    assert(!live && !locked);
    fault=f;chunks=hashes=capacities=slotReads[0]=slotReads[1]=0;
    gHost={true,false,&token,bounce};myron_root_start_ready=1;makeDisk(0);makeDisk(1);
}
int main(){
    uint64_t size=9;
    assert(myron_wlan_firmware_init()==EAGAIN);
    for(Fault f:{WrongBlock,TooLarge,Duplicate,Overlap,BadPrimary,BadMirror,WrongLength,
                 MediaError,BadAll,Split,NoModem,NoHeap,NoProtect,Poison,Untrusted,NoScratch,
                 PoisonAtCapacity,PoisonBeforeRead}){
        setup(f);assert(myron_wlan_firmware_init()!=0 && !live && !locked);
        assert(myron_wlan_pread("peach/amss20.bin",0,nullptr,0,&size)==EAGAIN && !size);
        if(f==Split)assert(hashes==8 && slotReads[0] && slotReads[1]);
        else if(f==BadAll)assert(hashes==2 && slotReads[0] && slotReads[1]);
        else if(f==MediaError||f==Poison)assert(slotReads[0]==1&&!slotReads[1]&&!hashes);
        else if(f!=NoProtect)assert(!hashes && !slotReads[0] && !slotReads[1]);
        if(f==PoisonAtCapacity)assert(!capacities && !chunks);
        if(f==PoisonBeforeRead)assert(capacities==1 && !chunks);
        myron_wlan_firmware_release();
    }
    for(Fault f:{None,Attention,BadFirst,SameRoot}){
        setup(f);assert(!myron_wlan_firmware_init()&&live==1&&!locked);
        unsigned mark=chunks;assert(!myron_wlan_firmware_init()&&chunks==mark);
        assert(capacities==(f==Attention?3u:f==SameRoot?1u:2u));
        assert(hashes==(f==BadFirst?7u:6u));
        assert(myron_wlan_pread("../amss20.bin",0,nullptr,0,&size)==ENOENT && !size);
        assert(myron_wlan_pread("peach/bd_p3.elf",0,nullptr,0,&size)==ENOENT);
        assert(myron_wlan_pread(nullptr,0,nullptr,1,nullptr)==EINVAL);
        unsigned i=0;gHost.poisoned=true; // no UFS access after verification
        for(const auto &file:MyronWlanFirmware::files){
            uint8_t data[10]={};
            assert(!myron_wlan_pread(file.name,0,nullptr,0,&size)&&size==file.bytes);
            assert(!myron_wlan_pread(file.name,size,nullptr,0,nullptr));
            assert(!myron_wlan_pread(file.name,size-10,data,10,nullptr));
            for(uint8_t c:data)assert(c==0x31+i);
            assert(myron_wlan_pread(file.name,size,data,1,nullptr)==EINVAL);
            assert(myron_wlan_pread(file.name,UINT64_MAX,data,1,nullptr)==EINVAL);
            assert(myron_wlan_pread(file.name,0,data,SIZE_MAX,nullptr)==EINVAL);
            assert(myron_wlan_pread(file.name,5,nullptr,4,nullptr)==EINVAL);
            ++i;
        }
        assert(chunks==mark);myron_wlan_firmware_release();myron_wlan_firmware_release();
        assert(!live && !locked);
    }
    puts("PASS P11U read-only firmware snapshot, GPT mirrors, six SHA-256 checks, slot isolation and transport failures");
}
