// Execute the staged IRQ and SGI routines against two banked, EOImode-0 GIC interfaces.
#include <cassert>
#include <cstdint>
#include <cstdio>
#include <cstdlib>

struct IOCPU {};
struct ArmCpu : IOCPU {
    unsigned logicalId;
    uint64_t affinity;
    void (*ipi_handler)();
    uint64_t signalTarget() const { return affinity; }
    void signalCPU(IOCPU *);
    void handleIpi(uint64_t);
    void interrupt();
};
#define OSDynamicCast(type, ptr) static_cast<type *>(ptr)

static constexpr uint32_t spurious = 1023, kIpiSpiBase = 1008;
struct Interface {
    uint32_t active = spurious, eois = 0;
    bool pending[1024]{};
    bool timerPosted = false, devicePosted = false;
};
static Interface banks[2];
static unsigned executing, remainingWakeups;
static bool gSpiIpi, repeatLevel;
static uintptr_t gDist = 1;
static uint64_t armcpu_ipi_interrupts, armcpu_timer_interrupts, armcpu_ipi_sent, armcpu_irq_long_drains;
static unsigned armcpu_irq_id, armcpu_irq_phase, armcpu_irq_drain_most, armcpu_spi_unhandled, armcpu_spi_unhandled_id;
static unsigned armcpu_core_sgi[8], armcpu_core_timer[8], myron_cross_ipis[8];
struct ArmCpuSpi { unsigned id; void (*handler)(void *); void *context; uint64_t count; };
static ArmCpuSpi gSpi[1];
static unsigned gSpiUsed;
static void panic(const char *, ...) { std::abort(); }

static uint64_t readIar() {
    auto &g = banks[executing];
    assert(g.active == spurious);
    for (unsigned id = 0; id < 1020; ++id) {
        if (g.pending[id]) {
            g.pending[id] = false;
            g.active = id;
            return id;
        }
    }
    return spurious;
}
static void writeEoi(uint64_t id) {
    auto &g = banks[executing];
    assert(id != spurious && g.active == id && !g.timerPosted && !g.devicePosted);
    g.active = spurious;
    ++g.eois;
}
static void sendSgi(uint64_t sgi) {
    // Myron's CPUs share Aff0=0. Aff1 selects CPU0 or CPU1.
    assert(sgi == 1 || sgi == 0x10001);
    banks[sgi >> 16].pending[0] = true;
}
static void spiIpiSend(uintptr_t dist, unsigned core) {
    assert(dist == gDist && core < 2);
    banks[core].pending[kIpiSpiBase + core] = true;
}
static void write32(uintptr_t dist, unsigned offset, uint32_t bits) {
    auto &g = banks[executing];
    assert(dist == gDist && bits == (1U << (g.active % 32)));
    const unsigned reg = (g.active / 32) * 4;
    if (offset == 0x280 + reg) g.pending[g.active] = false;
    else assert(offset == 0x180 + reg);
    g.devicePosted = true;
}
static void syncDevice() { banks[executing].devicePosted = false; }
static void syncTimer() { banks[executing].timerPosted = false; }
static void rtclock_intr(unsigned) {
    auto &g = banks[executing];
    assert(g.active == 27);
    g.timerPosted = true;
    g.pending[27] = repeatLevel;
}
static void peripheral(void *context) {
    auto &g = banks[executing];
    assert(context == &gSpi[0] && g.active == 52);
    g.devicePosted = true;
}

#include "irq.inc"

static void receive();
static ArmCpu cores[] = {{{}, 0, 0, receive}, {{}, 1, 0x100, receive}};
static void receive() {
    // At XNU's callback the previous signal must already be deactivated. A
    // peer can post the same INTID while this callback is still processing it.
    assert(banks[executing].active == spurious);
    if (remainingWakeups != 0) {
        --remainingWakeups;
        cores[1 - executing].signalCPU(&cores[executing]);
    }
}

int main() {
    for (executing = 0; executing < 2; ++executing) {
        auto &cpu = cores[executing];
        auto &g = banks[executing];
        cpu.interrupt();
        assert(g.eois == 0);
        remainingWakeups = 79;
        cores[1 - executing].signalCPU(&cpu);
        cpu.interrupt();
        assert(g.eois == kIrqBudget && g.pending[0] && armcpu_irq_phase == 0);
        cpu.interrupt();
        cpu.interrupt();
        assert(g.eois == 80 && !g.pending[0] && armcpu_core_sgi[executing] == 80);
        assert(myron_cross_ipis[executing] == 80);

        gSpiIpi = true;
        remainingWakeups = 1;
        cores[1 - executing].signalCPU(&cpu);
        cpu.interrupt();
        assert(g.eois == 82 && !g.pending[kIpiSpiBase + executing]);
        gSpiIpi = false;

        gSpi[0] = {52, peripheral, &gSpi[0], 0};
        gSpiUsed = 1;
        g.pending[27] = g.pending[52] = g.pending[53] = true;
        cpu.interrupt();
        assert(g.eois == 85 && gSpi[0].count == 1 && armcpu_spi_unhandled_id == 53);
        // A level source that keeps asserting cannot hold one exception frame forever.
        repeatLevel = g.pending[27] = true;
        cpu.interrupt();
        assert(g.pending[27] && armcpu_core_timer[executing] == kIrqBudget + 1);
        repeatLevel = false;
        cpu.interrupt();
        assert(!g.pending[27] && g.active == spurious);
    }
    assert(armcpu_irq_long_drains == 6 && armcpu_irq_drain_most == kIrqBudget);
    assert(armcpu_ipi_interrupts == 164 && armcpu_ipi_sent == 164 && armcpu_spi_unhandled == 2);
    std::puts("PASS both affinities, repeated same-IPI wakeups, bounded IRQ return, timer/device clear before EOI");
}
