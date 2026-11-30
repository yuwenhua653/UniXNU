// Execute the board GIC setup with posted disables and an independent local CPU interface.
#include <cassert>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <initializer_list>

struct ArmCpu {
    uintptr_t dist, redistBase, redist{};
    uint64_t redistSize, affinity;
    bool secondary;
    bool wakeRedistributor(bool local);
    void enableGic();
};
alignas(8) static unsigned char frames[0x60000];
static constexpr uintptr_t distBase = 0x1000;
static constexpr uint64_t gRedistStride = 0x40000;
static uint32_t armcpu_gic_typer_probe[2], armcpu_gic_boot[8], armcpu_gic_ready;
static uint64_t gBootAffinity, coreAffinity;
static bool gRemoteGic, posted, allowCompletion;
static uint32_t enabled, distWrites, interfaces;

static void panic(const char *) { std::abort(); }
static uint32_t read32(uintptr_t, unsigned) { return 0; }
static void write32(uintptr_t base, unsigned offset, uint32_t value) {
    if (base == distBase) {
        assert(offset == 0);
        ++distWrites;
    } else if (base >= reinterpret_cast<uintptr_t>(frames) &&
               (base - reinterpret_cast<uintptr_t>(frames)) % gRedistStride == 0x10000) {
        if (offset == 0x180) {
            posted = true;
            enabled &= ~value;
        } else {
            assert(!posted);
            if (offset == 0x100) enabled |= value;
        }
    }
}
static bool waitClear(uintptr_t base, unsigned offset, uint32_t mask) {
    if (base != distBase && offset == 0 && mask == 8 && posted) {
        if (!allowCompletion) return false;
        posted = false;
    }
    return true;
}

#include "gic.inc"

int main() {
    const uintptr_t base = reinterpret_cast<uintptr_t>(frames);
    const uint64_t second = (uint64_t{0x100} << 32) | 16;
    std::memcpy(frames + gRedistStride + 8, &second, sizeof second);
    for (bool remote : {false, true}) {
        ArmCpu cpu{distBase, base, 0, sizeof frames, 0x100, true};
        gRemoteGic = remote;
        coreAffinity = 0x80000100;
        allowCompletion = false;
        assert(!cpu.wakeRedistributor(!remote));
        assert(posted && interfaces == 0);
        allowCompletion = true;
        assert(cpu.wakeRedistributor(!remote));
        assert(cpu.affinity == 0x100);
        assert(cpu.redist == base + gRedistStride);
        cpu.enableGic();
        assert(enabled == ((1U << 27) | 1U) && distWrites == 0 && interfaces == 1);
        interfaces = enabled = 0;
    }
    ArmCpu boot{distBase, base, 0, sizeof frames, 0, false};
    ArmCpu wrong{distBase, base, 0, sizeof frames, 0x100, true};
    gRemoteGic = false;
    coreAffinity = 0x80000000;
    assert(!wrong.wakeRedistributor(true));
    assert(boot.wakeRedistributor(true));
    boot.enableGic();
    assert(boot.redist == base && distWrites == 1 && interfaces == 1);
    puts("PASS posted GIC disable, SGI0/PPI27 mask and bootstrap-only distributor on both redistributor paths");
}
