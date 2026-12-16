// SPDX-License-Identifier: BSD-2-Clause-Patent
// One BQ27Z561, per qcom/myron-charger-common.dtsi. No charger control,
// capacity from firmware, SMMU changes, or fallback battery percentages.
#include <IOKit/IOLib.h>
#include <IOKit/IODeviceMemory.h>
#include <IOKit/IOPlatformExpert.h>
#include <IOKit/pwr_mgt/IOPMPowerSource.h>
#include <kern/thread.h>
#include <libkern/libkern.h>
#include "MyronGauge.h"

namespace {
struct GaugePads {
    volatile uint32_t *base;
    uint32_t read(unsigned index,unsigned offset) {
        return base[(index*0x1000u+offset)/4u];
    }
    void control(unsigned index,unsigned config) {
        base[index*0x400u]=config;
        __asm__ volatile("dsb sy" ::: "memory");
    }
    void pause(unsigned us) { IODelay(us); }
};
static unsigned result,goodReads,failures,live;
static MyronGauge::Status readGauge(MyronGauge::Sample &s) {
    // TLMM peripheral aperture starts at 0xf100000, one 4-KiB pad each.
    // Map only while sampling; neither pad intersects touch or button input.
    IODeviceMemory *memory=IODeviceMemory::withRange(0xf100000ULL+52*0x1000,0x2000);
    if (!memory) return MyronGauge::Mapping;
    IOMemoryMap *map=memory->map(kIOMapAnywhere|kIOMapInhibitCache);
    memory->release();
    if (!map) return MyronGauge::Mapping;
    GaugePads pins{reinterpret_cast<volatile uint32_t *>(map->getVirtualAddress())};
    MyronGauge::Reader<GaugePads> reader(pins);
    const auto status=pins.base ? reader.sample(s) : MyronGauge::Mapping;
    map->release();
    return status;
}
}

class MyronBattery : public IOPMPowerSource {
    OSDeclareDefaultStructors(MyronBattery)
public:
    void publish(const MyronGauge::Sample &s) {
        setBatteryInstalled(true);
        setMaxCapacity(100);
        setCurrentCapacity(s.percent);
        setVoltage(s.mv);
        setAmperage(s.ma);
        // Positive gauge current means net flow into the pack. The gauge
        // cannot establish the presence or type of an external adapter.
        setIsCharging(s.ma>0);
        setProperty("AppleRawCurrentCapacity",static_cast<unsigned long long>(s.remaining),32);
        setProperty("AppleRawMaxCapacity",static_cast<unsigned long long>(s.full),32);
        updateStatus();
    }
};
OSDefineMetaClassAndStructors(MyronBattery, IOPMPowerSource)

static MyronBattery *makeSource() {
    IOService *parent=IOService::getPlatform();
    if (!parent) return nullptr;
    auto *source=new MyronBattery;
    if (!source) return nullptr;
    if (!source->init() || !source->attach(parent)) {
        source->release();
        return nullptr;
    }
    if (!source->start(parent)) {
        source->detach(parent);
        source->release();
        return nullptr;
    }
    source->setName("battery");
    source->setProperty("DeviceName","bq27z561");
    return source;
}

// Single worker, independent of the input and display work loops. Do not
// register an empty source. Withdraw an old source after three missed reads.
static void updateGauge(MyronBattery *&source,MyronGauge::Freshness &age) {
    MyronGauge::Sample s{};
    auto status=readGauge(s);
    if (status==MyronGauge::Valid) {
        const bool first=!source;
        if (first) source=makeSource();
        if (source) {
            source->publish(s);
            if (first) source->registerService();
            __atomic_store_n(&live,1u,__ATOMIC_RELEASE);
            __atomic_fetch_add(&goodReads,1u,__ATOMIC_RELAXED);
        } else status=MyronGauge::Registry;
    }
    if (status!=MyronGauge::Valid) __atomic_fetch_add(&failures,1u,__ATOMIC_RELAXED);
    if (age.expire(status==MyronGauge::Valid) && source) {
        if (source->terminate()) {
            source->release();
            source=nullptr;
            __atomic_store_n(&live,0u,__ATOMIC_RELEASE);
        } else status=MyronGauge::Stale;
    }
    __atomic_store_n(&result,unsigned(status),__ATOMIC_RELEASE);
}

extern "C" void myron_battery_worker(void *,wait_result_t) {
    MyronBattery *source=nullptr;
    MyronGauge::Freshness age{};
    for (;;) {
        updateGauge(source,age);
        IOSleep(15000);
    }
}
extern "C" void myron_battery_inactive(bool disabled) {
    __atomic_store_n(&result,unsigned(disabled?MyronGauge::Disabled:MyronGauge::Registry),__ATOMIC_RELEASE);
}
extern "C" size_t myron_battery_snapshot(char *out,size_t cap) {
    if (!out || !cap) return 0;
    int n=snprintf(out,cap,"[myron battery] status=%u ok=%u fail=%u live=%u\n",
        __atomic_load_n(&result,__ATOMIC_ACQUIRE),__atomic_load_n(&goodReads,__ATOMIC_RELAXED),
        __atomic_load_n(&failures,__ATOMIC_RELAXED),__atomic_load_n(&live,__ATOMIC_ACQUIRE));
    return n<0 ? 0 : (size_t(n)<cap ? size_t(n) : cap-1);
}
