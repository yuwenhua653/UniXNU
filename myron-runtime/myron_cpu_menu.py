"""Build graphical dual-core and single-core entries and a dual-core boot trace."""
import json
import tomllib

DUAL_ARGS = ('cpus=2', 'sheng-smp=1', 'armcpu-self-ipi=1')
CPU_KEYS = {'cpus', 'cpumask', 'sheng-smp', 'sheng-smp-gic', 'armcpu-self-ipi', 'armcpu-spi-ipi', 'armcpu-skip-gic'}
DUAL_ID = 'myron27-startup-probe'
SINGLE_ID = 'myron27-single-cpu'
TRACE_ID = 'myron27-dual-trace'
POSTER_ARG = 'myron-poster-dir-class=1'


def poster_args(line):
    return [arg for arg in line.split() if arg.partition('=')[0] == 'myron-poster-dir-class']


def control_args(line):
    args = line.split()
    progress = [arg for arg in args if arg.startswith('boot-progress=')]
    if progress != ['boot-progress=3'] or '-v' in args or any(arg.startswith('myron-boot-trace=') for arg in args):
        raise ValueError('Normal CPU menu entries use graphical boot')
    cpu_args = [arg for arg in args if arg.split('=', 1)[0] in CPU_KEYS]
    if sorted(cpu_args) != sorted(DUAL_ARGS):
        raise ValueError('Unexpected dual-CPU boot arguments')
    return ' '.join('cpus=1' if arg == 'cpus=2' else arg for arg in args if arg not in DUAL_ARGS[1:])


def single_entry(dual):
    return dict(dual, id=SINGLE_ID, title='iOS 27 - 4 GiB / 1 CPU', args=control_args(dual['args']))


def trace_entry(dual):
    return dict(dual, id=TRACE_ID, title='iOS 27 - 2 CPUs / Boot trace', args=dual['args'] + ' myron-boot-trace=1')


def verify_cpu_menu(menu):
    dual, single, trace, tools = menu['entry']
    if menu['boot'] != {'timeout': 5, 'rotate': 0, 'default': DUAL_ID}:
        raise ValueError('Expected a five-second dual-CPU default')
    if dual['id'] != DUAL_ID or dual['type'] != 'xnu' or tools.get('id') != 'myron27-tools' or tools.get('action') != 'tools':
        raise ValueError('Unexpected boot entries')
    # Keep the ordinary dual-core entry as the only opt-in. Reconstruct the
    # common arguments exactly so comparison entries cannot inherit its flag.
    if poster_args(dual['args']) != [POSTER_ARG] or not dual['args'].endswith(' ' + POSTER_ARG):
        raise ValueError('Expected one PosterBoard option on the default entry')
    base = dict(dual, args=dual['args'].removesuffix(' ' + POSTER_ARG))
    if single != single_entry(base) or trace != trace_entry(base):
        raise ValueError('CPU entries changed an unrelated boot input')
    if any(len(entry['args'].encode('ascii')) > 1000 for entry in (dual, single, trace)):
        raise ValueError('Boot arguments exceed the payload limit')


def verify_root_menu(menu, kernel_args, *, startup_probe):
    """Return the default XNU entry after checking the menu read from the FAT."""
    boot = menu['boot']
    if startup_probe:
        verify_cpu_menu(menu)
    elif boot['timeout'] != -1 or boot['rotate'] != 0 or 'boot-progress=3' in kernel_args.split():
        raise ValueError('Manual root boot must wait for selection')

    selected = [entry for entry in menu['entry'] if entry['id'] == boot['default']]
    if len(selected) != 1 or selected[0].get('type') != 'xnu' or selected[0].get('path') != 'Payloads/kernel.macho':
        raise ValueError('Expected one default XNU kernel entry in the root payload')
    entry = selected[0]
    if entry['args'] != kernel_args:
        raise ValueError('Default FAT entry arguments differ from the payload report')
    flags = [arg for arg in kernel_args.split() if arg.partition('=')[0] == 'myron27-dyld-startup']
    expected_flag = f'myron27-dyld-startup={int(startup_probe)}'
    if (startup_probe or flags) and flags != [expected_flag]:
        raise ValueError('Default FAT entry startup flag differs from the requested mode')
    return entry


def add_control(text):
    header, _, tools = text.split('[[entry]]\n')
    menu = tomllib.loads(text)
    if menu['boot'] != {'timeout': -1, 'rotate': 0, 'default': 'myron27-kernel'}:
        raise ValueError('Unexpected root boot configuration')
    original = menu['entry'][0]
    if original['id'] != 'myron27-kernel' or original['type'] != 'xnu':
        raise ValueError('Missing normal root entry')
    if poster_args(original['args']):
        raise ValueError('PosterBoard option cannot be shared across the menu')
    dual = dict(original, id=DUAL_ID, title='iOS 27 - 4 GiB / 2 CPUs')
    header = header.replace('timeout = -1', 'timeout = 5').replace('"myron27-kernel"', json.dumps(DUAL_ID))
    entries = [dict(dual, args=dual['args'] + ' ' + POSTER_ARG), single_entry(dual), trace_entry(dual)]
    result = header + ''.join('[[entry]]\n' + ''.join(f'{key} = {json.dumps(value)}\n' for key, value in entry.items())
                              for entry in entries) + '[[entry]]\n' + tools
    verify_cpu_menu(tomllib.loads(result))
    return result
