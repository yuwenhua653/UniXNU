"""Exercise the firmware RAM boundary, loader CPU selection and XNU registration callbacks."""
import argparse
import subprocess
import sys
import tempfile
from pathlib import Path


def function(source, signature):
    start = source.index(signature)
    end = source.index('\n}', start) + 2
    return source[start:end]


def check_gic(cpu, work, cxx):
    local = function(cpu, 'bool ArmCpu::wakeRedistributor (')
    enable = function(cpu, 'void ArmCpu::enableGic (')
    gpio_mask = next(line for line in cpu.splitlines() if line.startswith('static const uint32_t kSgiPpiEnable'))
    # Hardware MMIO calls run verbatim. Only EL1 system-register instructions are replaced on the host.
    import re
    def system_register(match):
        op, output = match.group(1), match.group(2)
        if op.startswith('mrs'):
            return f'{output} = ' + ('coreAffinity;' if 'mpidr_el1' in op else '1;')
        if 'msr icc_igrpen1_el1' in op:
            return 'assert(!posted); ++interfaces;'
        return '(void)0;'
    asm = r'__asm__ volatile \("([^"]+)"(?: : "=r" \((\w+)\))?[^;]*?\);'
    body = re.sub(asm, system_register, local + '\n' + enable)
    assert '__asm__' not in body
    (work / 'gic.inc').write_text(gpio_mask + '\n' + body)
    src = Path(__file__).with_name('myron_gic_host.cpp')
    exe = work / 'gic-test'
    subprocess.run([cxx, '-std=c++17', '-Wall', '-Wextra', '-Werror', '-I', str(work),
                    str(src), '-o', str(exe)], check=True)
    subprocess.run([str(exe)], check=True)
    secondary = function(cpu, 'void ArmCpu::initCPU (').split('if (!boot) { panic ("ArmCpu: secondary/resume')[0]
    assert secondary.index('ml_install_interrupt_handler (') < secondary.index('enableGic ()') < secondary.index('enableCPUTimeBase (true)')


def check_irq(cpu, work, cxx):
    # Replay the driver's dispatch and SGI routing. Only privileged register accesses use the GIC model.
    bodies = [function(cpu, signature) for signature in (
        'static inline uint64_t acknowledgeInterrupt (', 'static inline void completeInterrupt (',
        'void __attribute__((noinline)) ArmCpu::handleIpi (', 'void ArmCpu::interrupt (',
        'void ArmCpu::signalCPU (',
    )]
    budget = next(line for line in cpu.splitlines() if line.startswith('static constexpr unsigned kIrqBudget'))
    body = '\n'.join([budget, *bodies])
    registers = {
        r'__asm__ volatile ("mrs %0, icc_iar1_el1\n\tdsb sy" : "=r" (id) :: "memory");': 'id = readIar();',
        r'__asm__ volatile ("msr icc_eoir1_el1, %0\n\tisb" :: "r" (id) : "memory");': 'writeEoi(id);',
        r'__asm__ volatile ("dsb ishst\n\tmsr icc_sgi1r_el1, %0\n\tisb" :: "r" (sgi) : "memory");': 'sendSgi(sgi);',
        '__asm__ volatile ("isb" ::: "memory");': 'syncTimer();',
        '__asm__ volatile ("dsb sy" ::: "memory");': 'syncDevice();',
    }
    for asm, operation in registers.items():
        assert asm in body
        body = body.replace(asm, operation)
    assert '__asm__' not in body
    (work / 'irq.inc').write_text(body)
    exe = work / 'irq-test'
    subprocess.run([cxx, '-std=c++17', '-Wall', '-Wextra', '-Werror', '-I', str(work),
                    str(Path(__file__).with_name('myron_irq_host.cpp')), '-o', str(exe)], check=True)
    subprocess.run([str(exe)], check=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--device', type=Path, required=True)
    parser.add_argument('--xnu', type=Path, help='Pinned XNU checkout for the RELEASE/device link check')
    parser.add_argument('--upstream', type=Path, help='Pinned UniXNU checkout for the same check')
    parser.add_argument('--cc', default='clang')
    parser.add_argument('--cxx', default='clang++')
    args = parser.parse_args()
    if bool(args.xnu) != bool(args.upstream):
        parser.error('--xnu and --upstream must be supplied together')
    device = args.device.resolve()
    sys.path.insert(0, str(device))
    from prepare_firmware_source import snapshot
    files = snapshot()['files']
    board = 'Platforms/Xiaomi/myronPkg/Library/MyronBootManagerLib/'
    memory = files[board + 'BootMemory.c']['content']
    loader = (device / 'loader/Handoff.h').read_text()
    cpu = (device / 'drivers/ArmCpu/ArmCpu.cpp').read_text()
    with tempfile.TemporaryDirectory() as work:
        work = Path(work)
        check_gic(cpu, work, args.cxx)
        check_irq(cpu, work, args.cxx)
        (work / 'memory.inc').write_text('\n'.join([
            files[board + 'MemoryWindow.h']['content'],
            function(memory, 'STATIC UINT64 WindowCells ('),
            function(memory, 'STATIC BOOLEAN WindowOverlap ('),
            function(memory, 'STATIC BOOLEAN WindowReg ('),
            function(loader, 'STATIC BOOLEAN MyronCpuProfile ('),
        ]))
        boot = function(cpu, 'bool ArmCpu::start (')
        assert boot.index('myronWakeNs = myronWakeLatencyNs (gSmpWanted)') < boot.index(
            'info.powergate_latency = myronWakeNs;') < boot.index('ml_processor_register (&info')
        (work / 'actual.inc').write_text('\n'.join([
            function(cpu, 'static uint32_t myronWakeLatencyNs ('),
            function(cpu, 'extern "C" __attribute__((used, noinline)) size_t myron_compute_snapshot ('),
            function(cpu, 'bool ArmCpu::finishSecondary ('),
            function(cpu, 'void ArmCpu::registerSecondaryThread ('),
            function(cpu, 'kern_return_t ArmCpu::startCPU ('),
        ]))
        exe = work / 'compute-test'
        memory_object = work / 'memory.o'
        subprocess.run([args.cc, '-std=c11', '-Wall', '-Wextra', '-Werror', '-I', str(work),
                        '-c', str(Path(__file__).with_name('myron_compute_memory_host.c')),
                        '-o', str(memory_object)], check=True)
        host = [args.cxx, '-std=c++17', '-Wall', '-Wextra', '-Werror', '-I', str(work),
                str(Path(__file__).with_name('myron_compute_host.cpp'))]
        if not args.xnu:
            subprocess.run([*host, str(memory_object), '-o', str(exe)], check=True)
            subprocess.run([str(exe)], check=True)
            return

        from test_myron_user_va_geometry import apply_selected
        startup = 'osfmk/kern/startup.c'
        header = 'osfmk/kern/boot_progress.h'
        applied = apply_selected(args, work, (startup, header))
        assert 'myron-cpu-boot-stage.patch' in applied
        source = function((work / startup).read_text(), '__attribute__((used)) void\nmyron_cpu_boot_stage(')
        bridge = work / 'cpu-stage.c'
        bridge.write_text('#include <kern/boot_progress.h>\n' + source + '\n')
        for recorder in (False, True):
            obj = work / 'cpu-stage.o'
            driver = work / 'cpu.o'
            lto = [] if recorder else ['-flto']
            flags = ['-DMYRON_EARLY_PROGRESS=1'] if recorder else []
            subprocess.run([args.cc, '-std=c11', '-Wall', '-Wextra', '-Werror', '-DXNU_BOOT_PROGRESS=0',
                            *flags, *lto, '-I', str(work / 'osfmk'), '-c', str(bridge), '-o', str(obj)], check=True)
            test_flags = ['-DMYRON_TEST_RECORDER'] if recorder else []
            subprocess.run([*host, '-DMYRON_TEST_STAGE_LINK', *test_flags, '-c', '-o', str(driver)], check=True)
            subprocess.run([args.cxx, *lto, str(driver), str(memory_object), str(obj), '-o', str(exe)], check=True)
            subprocess.run([str(exe)], check=True)
        print('PASS reference links without recorder; device records CPU registration, PSCI and scheduler stages')


if __name__ == '__main__':
    main()
