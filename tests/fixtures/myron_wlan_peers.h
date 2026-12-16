// SPDX-License-Identifier: MIT
// Host peers for the same read-only registry path compiled into MyronBootLog.
#pragma once
#include <vector>
namespace WlanPeers {
static int references,queries;
struct OSObject {
    virtual ~OSObject()=default;
    void retain(){++references;}
    void release(){assert(references>0);--references;}
};
#define OSDynamicCast(type,value) dynamic_cast<type *>(value)
struct OSNumber:OSObject {
    uint64_t value;
    explicit OSNumber(uint64_t n):value(n){}
    uint64_t unsigned64BitValue() const{return value;}
};
struct OSData:OSObject {
    const void *p;
    unsigned len;
    OSData(const void *src,unsigned n):p(src),len(n){}
    unsigned getLength() const{return len;}
    const void *getBytesNoCopy() const{return p;}
};
struct OSString:OSObject {
    const char *s;
    explicit OSString(const char *str):s(str){}
    bool isEqualTo(const char *v) const{return !strcmp(s,v);}
};
constexpr const char *kIOBSDNameKey="BSD Name";
constexpr unsigned gIODTPlane=5;
struct IORegistryEntry:OSObject {
    OSObject *v=nullptr,*d=nullptr,*mac=nullptr,*name=nullptr;
    OSObject *copyProperty(const char *key){
        auto *obj=!strcmp(key,"vendor-id")?v:!strcmp(key,"device-id")?d:!strcmp(key,kIOBSDNameKey)?name:mac;
        if(obj)obj->retain();
        return obj;
    }
    static IORegistryEntry *fromPath(const char *,unsigned);
};
static IORegistryEntry dt,chosen,pci,ctl,nic,stack;
static bool deviceTree,service,overflow,noMatch;
IORegistryEntry *IORegistryEntry::fromPath(const char *path,unsigned plane){
    assert(plane==gIODTPlane);
    if(!deviceTree)return nullptr;
    auto *entry=!strcmp(path,"/chosen")?&chosen:&dt;
    entry->retain();return entry;
}
struct OSDictionary:OSObject {const char *name=nullptr;};
struct OSIterator:OSObject {
    unsigned index=0;
    std::vector<OSObject *> entries;
    OSObject *getNextObject(){return index<entries.size()?entries[index++]:nullptr;}
};
struct IOService {
    static OSDictionary *serviceMatching(const char *name){
        static OSDictionary dict;
        ++queries;
        if(noMatch)return nullptr;
        dict.name=name;dict.retain();return &dict;
    }
    static OSIterator *getMatchingServices(OSDictionary *match){
        static OSIterator it;
        it.entries.clear();it.index=0;
        if(!strcmp(match->name,"IONetworkStack"))it.entries.push_back(&stack);
        else if(!strcmp(match->name,"IONetworkInterface"))it.entries.push_back(&nic);
        else if(!service)return nullptr;
        else if(!strcmp(match->name,"IOPCIDevice"))it.entries.assign(overflow?65:1,&pci);
        else if(!strcmp(match->name,"IO80211Controller"))it.entries.push_back(&ctl);
        else if(!strcmp(match->name,"IO80211Interface"))it.entries.push_back(&nic);
        else assert(false);
        it.retain();return &it;
    }
};
}
using namespace WlanPeers;
#include "MyronWlan.h"
#undef OSDynamicCast
static void checkWlanRegistry(){
    using namespace MyronWlan;
    char line[194];
    OSNumber vendor(0x17cb),other(0x17cc),wrongWidth(0x10000110eULL);
    OSString en0("en0"),en1("en1");
    uint32_t id=0x110e;
    uint8_t mac[6]={2,0x31,0x23,4,5,6};
    OSData address(mac,6),device(&id,4);
    nic.name=&en0;
    assert(!snapshot(nullptr,127,0));
    assert(snapshot(line,192,1)<191 && !references && queries==5);
    assert(strstr(line,"stack=1 pci=0 peach=0 dt=0") && strstr(line,"if=0 en0=1 wifi_en0=0"));
    deviceTree=service=true;dt.mac=chosen.mac=ctl.mac=&address;pci.v=&vendor;pci.d=&device;
    snapshot(line,192,30);assert(queries==5 && strstr(line,"peach=0"));
    snapshot(line,192,31);assert(queries==10 && !references);
    assert(strstr(line,"stack=1 pci=1 peach=1 dt=1 chosen_mac=1 dt_mac=1 ctl=1 ctl_mac=1 if=1 en0=1 wifi_en0=1"));
    assert(!strstr(line,"02:31") && !strstr(line,"023123"));
    for(size_t cap=0;cap<=192;++cap){
        memset(line,0x55,sizeof line);
        size_t n=snapshot(line,cap,32);
        assert(line[cap]==0x55 && (cap?(n<cap && !line[n]):!n));
    }
    State s{};
    nic.name=&en1;mac[0]=1;pci.v=&other;sample(s,40);
    assert(!s.peach && !s.controllerMac && !s.chosenMac && !s.dtMac && !s.wifiEn0);
    pci.v=&vendor;pci.d=&wrongWidth;memset(mac,0,sizeof mac);sample(s,41);
    assert(!s.peach && !s.dtMac && !s.controllerMac);
    pci.d=&device;device.len=3;mac[0]=2;address.len=5;sample(s,42);
    assert(!s.peach && !s.chosenMac && !s.dtMac);
    device.len=2;overflow=true;sample(s,43);
    assert(s.errors==1 && s.pci==64 && s.peach==64);
    noMatch=true;sample(s,44);assert(s.errors==5 && !s.stack && !references);
    noMatch=overflow=service=deviceTree=false;nic.name=nullptr;
    dt.mac=chosen.mac=ctl.mac=pci.v=pci.d=nullptr;
}
