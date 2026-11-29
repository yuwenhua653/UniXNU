// Host doubles for the FDT property, IOKit and XNU calls used by actual.inc.
#include <cassert>
#include <cstdint>
#include <cstdio>
#include <cstring>

extern "C" void run_memory_and_loader_checks(void);

using kern_return_t = int;
using wait_result_t = int;
using vm_offset_t = uintptr_t;
using perfmon_interrupt_handler_func = void (*)();
constexpr int KERN_SUCCESS = 0, KERN_FAILURE = 5, KERN_NOT_SUPPORTED = 46;
enum { kIOCPUStateUninitalized, kIOCPUStateRunning, kNeverInitialized };
struct ArmCpu {
    unsigned dist{}, redistBase{}, redistSize{}, logicalId{1}, affinity{0x100};
    bool secondary{true};
    int machProcessor{}, ipi_handler{}, state{kNeverInitialized}, published{};
    void setCPUNumber(unsigned id) { assert(id == logicalId); }
    void setCPUState(int value) { state = value; }
    bool wakeRedistributor(bool) { return false; }
    void registerService() { ++published; }
    bool finishSecondary();
    kern_return_t startCPU(vm_offset_t, vm_offset_t);
    static void registerSecondaryThread(void *, wait_result_t);
};
struct ml_processor_info_t { ArmCpu *cpu_id; unsigned phys_id, log_id, cluster_id, cluster_type; };
static int ml_get_cluster_number(unsigned) { return 1; }
static int clusterType(unsigned) { return 0; }
static unsigned gDist = 1, gFrames = 2, gFramesSize = 3;
static bool gRemoteGic;
static int armcpu_smp_step[2], armcpu_smp_fail[2], armcpu_smp_psci_rc[2];
static int armcpu_smp_conduit, psci_calls;
static char LowResetVectorBase[1], ResetHandlerData[1], const_boot_args[1];
static bool psciConduit(bool *hvc) { *hvc = false; return true; }
static vm_offset_t ml_static_vtop(vm_offset_t p) { return p; }
static void cleanToMemory(const void *, size_t) {}
enum Registration { Success, Rejected, PsciRefused };
static Registration mode;
static int64_t psciCall(bool hvc, uint64_t fn, uint64_t cpu, uint64_t entry, uint64_t ctx) {
    assert(!hvc && fn == 0xc4000003 && cpu == 0x100 && ctx == 0);
    assert(entry == reinterpret_cast<vm_offset_t>(LowResetVectorBase) && armcpu_smp_step[1] == 4);
    ++psci_calls;
    return mode == PsciRefused ? -3 : 0;
}
static int registrations, completions, exits;
static int ml_processor_register(ml_processor_info_t *info, int *, int *, perfmon_interrupt_handler_func *) {
    ++registrations;
    assert(info->phys_id == 0x100 && info->log_id == 1 && info->cluster_id == 1);
    assert(info->cpu_id->state == kIOCPUStateUninitalized && armcpu_smp_step[1] == 3);
    if (mode == Rejected) return 1;
    // XNU 12377 can enter initCPU while ml_processor_register is on the stack.
    if (info->cpu_id->startCPU(0, 0) == KERN_SUCCESS) {
        info->cpu_id->setCPUState(kIOCPUStateRunning);
        armcpu_smp_step[1] = 7;
    }
    return KERN_SUCCESS;
}
struct Topology { unsigned num_cpus; };
static const Topology *ml_get_topology_info() { static const Topology topology{2}; return &topology; }
static void ml_cpu_init_completed() { ++completions; }
static int current_thread() { return 1; }
static void thread_terminate(int) { ++exits; }

#ifdef MYRON_TEST_STAGE_LINK
extern "C" void myron_cpu_boot_stage(const char *);
#else
static void myron_cpu_boot_stage(const char *) {}
#endif

#ifdef MYRON_TEST_RECORDER
static unsigned recorded;
extern "C" void boot_progress_stage(const char *message) {
    static const char *const expected[] = {
        "CPU1: registering with XNU",
        "CPU1: registering with XNU", "CPU1: PSCI CPU_ON", "CPU1: PSCI refused",
        "CPU1: registering with XNU", "CPU1: PSCI CPU_ON", "CPU1: PSCI accepted",
        "CPU1: waiting for scheduler startup", "CPU1: scheduler startup completed"
    };
    assert(recorded < sizeof(expected) / sizeof(expected[0]));
    assert(std::strcmp(message, expected[recorded]) == 0);
    ++recorded;
}
#endif

#include "actual.inc"

int main() {
    run_memory_and_loader_checks();
    ArmCpu failed, denied, ok;
    mode = Rejected;
    ArmCpu::registerSecondaryThread(&failed, 0);
    assert(armcpu_smp_fail[1] == 4 && failed.published == 0 && completions == 0);
    mode = PsciRefused;
    ArmCpu::registerSecondaryThread(&denied, 0);
    assert(denied.state != kIOCPUStateRunning && completions == 0 && armcpu_smp_psci_rc[1] == -3);
    mode = Success;
    ArmCpu::registerSecondaryThread(&ok, 0);
    assert(ok.published == 1 && ok.state == kIOCPUStateRunning && armcpu_smp_step[1] == 7);
    assert(registrations == 3 && exits == 3 && completions == 1);
    assert(psci_calls == 2 && armcpu_smp_conduit == 1 && armcpu_smp_psci_rc[1] == 0);
#ifdef MYRON_TEST_RECORDER
    assert(recorded == 9);
#endif
    puts("PASS 64-bit RAM coverage/reservation boundaries, CPU policy, reentrant secondary registration and refusal paths");
}
