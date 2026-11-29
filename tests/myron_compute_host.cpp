// Host doubles for the FDT property, IOKit and XNU calls used by actual.inc.
#include <cassert>
#include <cstdint>
#include <cstdio>
#include <cstring>

extern "C" void run_memory_and_loader_checks(void);

using kern_return_t = int;
using wait_result_t = int;
using perfmon_interrupt_handler_func = void (*)();
constexpr int KERN_SUCCESS = 0;
enum { kIOCPUStateUninitalized, kIOCPUStateRunning, kNeverInitialized };
struct ArmCpu {
    unsigned dist{}, redistBase{}, redistSize{}, logicalId{1}, affinity{0x100};
    int machProcessor{}, ipi_handler{}, state{kNeverInitialized}, published{};
    void setCPUNumber(unsigned id) { assert(id == logicalId); }
    void setCPUState(int value) { state = value; }
    bool wakeRedistributor(bool) { return false; }
    void registerService() { ++published; }
    bool finishSecondary();
    static void registerSecondaryThread(void *, wait_result_t);
};
struct ml_processor_info_t { ArmCpu *cpu_id; unsigned phys_id, log_id, cluster_id, cluster_type; };
static int ml_get_cluster_number(unsigned) { return 1; }
static int clusterType(unsigned) { return 0; }
static unsigned gDist = 1, gFrames = 2, gFramesSize = 3;
static bool gRemoteGic;
static int armcpu_smp_step[2], armcpu_smp_fail[2], armcpu_smp_psci_rc[2];
enum Registration { Success, Rejected, PsciRefused };
static Registration mode;
static int registrations, completions, exits;
static int ml_processor_register(ml_processor_info_t *info, int *, int *, perfmon_interrupt_handler_func *) {
    ++registrations;
    assert(info->phys_id == 0x100 && info->log_id == 1 && info->cluster_id == 1);
    assert(info->cpu_id->state == kIOCPUStateUninitalized && armcpu_smp_step[1] == 3);
    if (mode == Rejected) return 1;
    // XNU 12377 can enter initCPU while ml_processor_register is on the stack.
    armcpu_smp_psci_rc[1] = mode == PsciRefused ? -3 : 0;
    if (mode == Success) {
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

static void boot_progress_stage(const char *) {}

#include "actual.inc"

int main() {
    run_memory_and_loader_checks();
    ArmCpu failed, denied, ok;
    mode = Rejected;
    ArmCpu::registerSecondaryThread(&failed, 0);
    assert(armcpu_smp_fail[1] == 4 && failed.published == 0 && completions == 0);
    mode = PsciRefused;
    ArmCpu::registerSecondaryThread(&denied, 0);
    assert(denied.state != kIOCPUStateRunning && completions == 0);
    mode = Success;
    ArmCpu::registerSecondaryThread(&ok, 0);
    assert(ok.published == 1 && ok.state == kIOCPUStateRunning && armcpu_smp_step[1] == 7);
    assert(registrations == 3 && exits == 3 && completions == 1);
    puts("PASS 64-bit RAM coverage/reservation boundaries, CPU policy, reentrant secondary registration and refusal paths");
}
