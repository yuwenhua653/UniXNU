"""Build phone entries for normal single-core boot and dual-core diagnosis."""
import json
import tomllib

DUAL_ARGS = ('cpus=2', 'sheng-smp=1', 'armcpu-self-ipi=1')
CPU_KEYS = {'cpus', 'cpumask', 'sheng-smp', 'sheng-smp-gic', 'armcpu-self-ipi', 'armcpu-spi-ipi', 'armcpu-skip-gic'}
DUAL_ID = 'myron27-startup-probe'
SINGLE_ID = 'myron27-single-cpu'
TRACE_ID = 'myron27-dual-trace'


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
    single, dual, trace, tools = menu['entry']
    if menu['boot'] != {'timeout': 5, 'rotate': 0, 'default': SINGLE_ID}:
        raise ValueError('Expected a five-second single-CPU default')
    if dual['id'] != DUAL_ID or dual['type'] != 'xnu' or tools.get('id') != 'myron27-tools' or tools.get('action') != 'tools':
        raise ValueError('Unexpected boot entries')
    if single != single_entry(dual) or trace != trace_entry(dual):
        raise ValueError('CPU entries changed an unrelated boot input')
    if len(trace['args'].encode('ascii')) > 1000:
        raise ValueError('Boot trace arguments exceed the payload limit')


def add_control(text):
    header, _, tools = text.split('[[entry]]\n')
    menu = tomllib.loads(text)
    if menu['boot'] != {'timeout': -1, 'rotate': 0, 'default': 'myron27-kernel'}:
        raise ValueError('Unexpected root boot configuration')
    original = menu['entry'][0]
    if original['id'] != 'myron27-kernel' or original['type'] != 'xnu':
        raise ValueError('Missing normal root entry')
    dual = dict(original, id=DUAL_ID, title='iOS 27 - 4 GiB / 2 CPUs')
    header = header.replace('timeout = -1', 'timeout = 5').replace('"myron27-kernel"', json.dumps(SINGLE_ID))
    entries = [single_entry(dual), dual, trace_entry(dual)]
    result = header + ''.join('[[entry]]\n' + ''.join(f'{key} = {json.dumps(value)}\n' for key, value in entry.items())
                              for entry in entries) + '[[entry]]\n' + tools
    verify_cpu_menu(tomllib.loads(result))
    return result
