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


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--device', type=Path, required=True)
    parser.add_argument('--cc', default='clang')
    parser.add_argument('--cxx', default='clang++')
    args = parser.parse_args()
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
        (work / 'memory.inc').write_text('\n'.join([
            files[board + 'MemoryWindow.h']['content'],
            function(memory, 'STATIC UINT64 WindowCells ('),
            function(memory, 'STATIC BOOLEAN WindowOverlap ('),
            function(memory, 'STATIC BOOLEAN WindowReg ('),
            function(loader, 'STATIC BOOLEAN MyronCpuProfile ('),
        ]))
        (work / 'actual.inc').write_text('\n'.join([
            function(cpu, 'bool ArmCpu::finishSecondary ('),
            function(cpu, 'void ArmCpu::registerSecondaryThread ('),
        ]))
        exe = work / 'compute-test'
        memory_object = work / 'memory.o'
        subprocess.run([args.cc, '-std=c11', '-Wall', '-Wextra', '-Werror', '-I', str(work),
                        '-c', str(Path(__file__).with_name('myron_compute_memory_host.c')),
                        '-o', str(memory_object)], check=True)
        subprocess.run([args.cxx, '-std=c++17', '-Wall', '-Wextra', '-Werror',
                        '-I', str(work), str(Path(__file__).with_name('myron_compute_host.cpp')),
                        str(memory_object), '-o', str(exe)], check=True)
        subprocess.run([str(exe)], check=True)


if __name__ == '__main__':
    main()
