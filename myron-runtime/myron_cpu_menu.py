"""Build and verify the two phone boot entries against the same payload."""
import json
import tomllib

DUAL_ARGS = ('cpus=2', 'sheng-smp=1', 'armcpu-self-ipi=1')
CONTROL_ID = 'myron27-single-cpu'


def control_args(line):
    args = line.split()
    progress = [arg for arg in args if arg.startswith('boot-progress=')]
    if progress != ['boot-progress=3'] or '-v' in args or any(arg.startswith('myron-boot-trace=') for arg in args):
        raise ValueError('Normal CPU menu entries use graphical boot')
    if any(args.count(arg) != 1 for arg in DUAL_ARGS):
        raise ValueError('Incomplete dual-CPU boot arguments')
    return ' '.join('cpus=1' if arg == 'cpus=2' else arg for arg in args if arg not in DUAL_ARGS[1:])


def verify_cpu_menu(menu):
    entries = menu['entry']
    if len(entries) != 3 or menu['boot'] != {'timeout': 5, 'rotate': 0, 'default': entries[0]['id']}:
        raise ValueError('Expected a five-second menu with a default, a control and tools')
    default, control, tools = entries
    if default['id'] != 'myron27-startup-probe' or tools.get('action') != 'tools':
        raise ValueError('Unexpected menu order')
    expected = dict(default, id=CONTROL_ID, title='iOS 27 - 4 GiB / 1 CPU - EXPERIMENTAL', args=control_args(default['args']))
    if control != expected or default.get('type') != 'xnu':
        raise ValueError('CPU control changed an unrelated boot input')


def add_control(text):
    text = text.replace('timeout = -1', 'timeout = 5')
    text = text.replace('myron27-kernel', 'myron27-startup-probe').replace(
        'MYRON iOS 27 root integration - unverified', 'iOS 27 - 4 GiB / 2 CPUs - EXPERIMENTAL')
    menu = tomllib.loads(text)
    default, tools = menu['entry']
    control = dict(default, id=CONTROL_ID, title='iOS 27 - 4 GiB / 1 CPU - EXPERIMENTAL', args=control_args(default['args']))
    marker = '[[entry]]\nid = ' + json.dumps(tools['id'])
    if text.count(marker) != 1:
        raise ValueError('Cannot locate the tools menu entry')
    entry = '[[entry]]\n' + ''.join(f'{key} = {json.dumps(value)}\n' for key, value in control.items())
    result = text.replace(marker, entry + marker)
    verify_cpu_menu(tomllib.loads(result))
    return result
