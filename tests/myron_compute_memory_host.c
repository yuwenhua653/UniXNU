#include <assert.h>
#include <stdint.h>
#include <stdbool.h>
#include <string.h>

#define STATIC static
#define CONST const
#define TRUE true
#define FALSE false
#define DEBUG(x) ((void)0)
#define CompareMem memcmp
#define MAX_UINT64 UINT64_MAX
typedef char CHAR8;
typedef int32_t INT32;
typedef uint8_t UINT8;
typedef uint32_t UINT32;
typedef uint64_t UINT64;
typedef size_t UINTN;
typedef bool BOOLEAN;
typedef void VOID;
enum { FDT_ERR_NOTFOUND = 1 };
struct Reg { UINT8 bytes[16]; int length; };
static const UINT8 *FdtGetProp(const void *fdt, int node, const char *name, int *length) {
    (void)node;
    const struct Reg *reg = fdt;
    assert(strcmp(name, "reg") == 0);
    *length = reg->length;
    return reg->bytes;
}
static bool WindowIovaOnly(const void *fdt, int node) { (void)fdt; (void)node; return false; }

#include "memory.inc"

static bool checkReg(UINT64 base, UINT64 size, bool ram, int length) {
    struct Reg reg = {{0}, length};
    for (int i = 0; i < 8; ++i) {
        reg.bytes[7-i] = (UINT8)(base >> (8*i));
        reg.bytes[15-i] = (UINT8)(size >> (8*i));
    }
    bool covered = false;
    return WindowReg(&reg, 1, 2, 2, ram, &covered) && (!ram || covered);
}
void run_memory_and_loader_checks(void) {
    _Static_assert(MYRON_XNU_BYTES == UINT64_C(0x100000000), "XNU RAM");
    _Static_assert(MYRON_WINDOW_SIZE == UINT64_C(0x102000000), "UEFI window");
    assert(checkReg(MYRON_WINDOW_BASE, UINT64_C(0x140000000), true, 16));
    assert(checkReg(MYRON_WINDOW_BASE, MYRON_WINDOW_SIZE, true, 16));
    assert(!checkReg(MYRON_WINDOW_BASE, MYRON_WINDOW_SIZE-1, true, 16));
    assert(!checkReg(MYRON_WINDOW_BASE+4096, MYRON_WINDOW_SIZE, true, 16));
    assert(!checkReg(MYRON_WINDOW_BASE, MYRON_WINDOW_SIZE, true, 12));
    assert(!checkReg(UINT64_MAX-4095, 4096, true, 16));
    assert(!checkReg(MYRON_WINDOW_END-4096, 4096, false, 16));
    assert(checkReg(MYRON_WINDOW_END, 4096, false, 16));
    assert(checkReg(MYRON_WINDOW_BASE-4096, 4096, false, 16));

    assert(MyronCpuProfile("cpus=1"));
    assert(MyronCpuProfile("serial=3 sheng-smp=1\tcpus=2 armcpu-self-ipi=1 "));
    const char *invalid[] = {"", "cpus=2", "cpus=2 sheng-smp=1", "cpus=1 cpus=1", "cpus=1 cpus", "cpus=1 cpumask",
        "cpus=2 sheng-smp=1 armcpu-self-ipi=1 armcpu-skip-gic=1",
        "cpus=1 armcpu-self-ipi=1", "cpus=2 sheng-smp=1 armcpu-self-ipi=1 cpumask=1",
        "cpus=2 sheng-smp=1 sheng-smp=1 armcpu-self-ipi=1",
        "cpus=2 sheng-smp=1 armcpu-self-ipi=1 armcpu-spi-ipi=1",
        "cpus=2 sheng-smp=1 armcpu-self-ipi=1 sheng-smp-gic=1"};
    for (size_t i = 0; i < sizeof(invalid)/sizeof(invalid[0]); ++i) assert(!MyronCpuProfile(invalid[i]));
}
