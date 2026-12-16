// SPDX-License-Identifier: MIT
// P11U / WCN7860: read the registered providers from the existing log worker.
// This is outside the UFS transfer lock and never runs in an interrupt path.
// No PCI config cycles, register writes, link requests or identity synthesis.
#pragma once
namespace MyronWlan {
struct State {
    unsigned sampled, errors, pci, peach, stack, controller, interfaceCount;
    unsigned en0, wifiEn0, adt, chosenMac, dtMac, controllerMac;
};

static inline bool pciID(IORegistryEntry *entry,const char *key,unsigned wanted)
{
    OSObject *value=entry->copyProperty(key);
    if(!value)return false;
    bool equal=false;
    if(auto *number=OSDynamicCast(OSNumber,value)) {
        equal=number->unsigned64BitValue()==wanted;
    } else if(auto *data=OSDynamicCast(OSData,value)) {
        unsigned v=0;
        const unsigned bytes=data->getLength();
        if((bytes==2 || bytes==4) && data->getBytesNoCopy()) {
            memcpy(&v,data->getBytesNoCopy(),bytes); // little-endian PCI IDs on arm64
            equal=v==wanted;
        }
    }
    value->release();
    return equal;
}

// Never return, copy to the snapshot, or print a MAC. The FDT and service
// checks are independent: a DT property alone does not indicate a live NIC.
static inline unsigned hasAddress(IORegistryEntry *entry,const char *key)
{
    OSObject *value=entry->copyProperty(key);
    if(!value)return 0;
    auto *data=OSDynamicCast(OSData,value);
    bool ok=false;
    if(data && data->getLength()==6) {
        auto *p=static_cast<const uint8_t *>(data->getBytesNoCopy());
        ok=p && !(p[0]&1u) && (p[0]|p[1]|p[2]|p[3]|p[4]|p[5]);
    }
    value->release();
    return unsigned(ok);
}

static inline bool isEn0(IORegistryEntry *entry)
{
    OSObject *value=entry->copyProperty(kIOBSDNameKey);
    if(!value)return false;
    auto *name=OSDynamicCast(OSString,value);
    bool result=name && name->isEqualTo("en0");
    value->release();
    return result;
}

enum Kind {Stack,Pci,Controller,Interface,Network};
static inline void inspect(State &s,Kind kind,const char *cls)
{
    OSDictionary *match=IOService::serviceMatching(cls);
    if(!match){++s.errors;return;}
    OSIterator *it=IOService::getMatchingServices(match);
    match->release();
    if(!it)return; // XNU also returns null for an empty match set.
    for(unsigned i=0;;++i) {
        OSObject *next=it->getNextObject();
        if(!next)break;
        if(i==64){++s.errors;break;}
        auto *entry=OSDynamicCast(IORegistryEntry,next);
        if(!entry){++s.errors;continue;}
        switch(kind) {
        case Stack:s.stack=1;break;
        case Pci:
            ++s.pci;
            if(pciID(entry,"vendor-id",0x17cb) && pciID(entry,"device-id",0x110e))++s.peach;
            break;
        case Controller:
            ++s.controller;
            s.controllerMac|=hasAddress(entry,"IOMACAddress");
            break;
        case Interface:
            ++s.interfaceCount;
            s.wifiEn0|=unsigned(isEn0(entry));
            break;
        case Network:s.en0|=unsigned(isEn0(entry));break;
        }
    }
    it->release();
}

static inline void sample(State &s,unsigned uptime)
{
    s={};s.sampled=uptime;
    if(IORegistryEntry *entry=IORegistryEntry::fromPath("/arm-io/wlan",gIODTPlane)) {
        s.adt=1;s.dtMac=hasAddress(entry,"local-mac-address");entry->release();
    }
    if(IORegistryEntry *entry=IORegistryEntry::fromPath("/chosen",gIODTPlane)) {
        s.chosenMac=hasAddress(entry,"mac-address-wifi0");entry->release();
    }
    inspect(s,Stack,"IONetworkStack");
    inspect(s,Pci,"IOPCIDevice");
    inspect(s,Controller,"IO80211Controller");
    inspect(s,Interface,"IO80211Interface");
    inspect(s,Network,"IONetworkInterface");
}

// One caller. A generic en0 (for example Ethernet) is not evidence of Wi-Fi.
// Entries count registry publications only, not power, carrier or association.
static inline size_t snapshot(char *out,size_t cap,unsigned uptime)
{
    if(!out || !cap)return 0;
    static State last{};
    static bool have;
    if(!have || uptime<last.sampled || uptime-last.sampled>=30u) {
        sample(last,uptime);have=true;
    }
    int n=snprintf(out,cap,"wlan_io s=%u err=%u stack=%u pci=%u peach=%u dt=%u chosen_mac=%u dt_mac=%u ctl=%u ctl_mac=%u if=%u en0=%u wifi_en0=%u\n",
        last.sampled,last.errors,last.stack,last.pci,last.peach,last.adt,last.chosenMac,last.dtMac,
        last.controller,last.controllerMac,last.interfaceCount,last.en0,last.wifiEn0);
    if(n<0){out[0]=0;return 0;}
    return size_t(n)<cap?size_t(n):cap-1;
}
}
