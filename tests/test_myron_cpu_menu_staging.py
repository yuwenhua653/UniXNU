"""Exercise the boot menu after both native passes reconstruct the same source tree."""
import importlib.util
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import tomllib
import unittest


REPO = Path(__file__).resolve().parents[1]
ARGS = 'serial=3 cpus=2 sheng-smp=1 armcpu-self-ipi=1 boot-progress=3 myron-data-grow=16'
ROOT_MENU = f'''version = 1
[boot]
timeout = -1
default = "myron27-kernel"
rotate = 0
[[entry]]
id = "myron27-kernel"
title = "MYRON iOS 27 root integration - unverified"
type = "xnu"
path = "Payloads/kernel.macho"
initrd = "Payloads/scratch-data.img"
args = "{ARGS}"
[[entry]]
id = "myron27-tools"
type = "action"
action = "tools"
'''


class BootMenuStagingTests(unittest.TestCase):
    def test_menu_survives_repeated_source_reconstruction(self):
        with tempfile.TemporaryDirectory() as directory:
            work = Path(directory)
            staged = work / 'myron-iphone27/device/myron27/myron_cpu_menu.py'
            expected = (REPO / 'myron-runtime/myron_cpu_menu.py').read_bytes()
            env = dict(os.environ, RUNNER_TEMP=directory)
            for pass_number in (1, 2):
                with self.subTest(pass_number=pass_number):
                    subprocess.run([sys.executable, REPO / 'myron27-build.py', '--source-only'],
                                   cwd=work, env=env, stdin=subprocess.DEVNULL, check=True)
                    self.assertEqual(staged.read_bytes(), expected)
                    spec = importlib.util.spec_from_file_location('staged_cpu_menu', staged)
                    module = importlib.util.module_from_spec(spec)
                    spec.loader.exec_module(module)
                    for bad in ('boot-progress=2', 'boot-progress=3 -v', 'boot-progress=2 boot-progress=3',
                                'boot-progress=3 myron-boot-trace=1'):
                        with self.subTest(args=bad), self.assertRaises(ValueError):
                            module.add_control(ROOT_MENU.replace('boot-progress=3', bad))
                    menu = tomllib.loads(module.add_control(ROOT_MENU))
                    module.verify_cpu_menu(menu)
                    single, dual, trace, tools = menu['entry']
                    self.assertEqual(menu['boot'], dict(timeout=5, default=single['id'], rotate=0))
                    self.assertEqual(dual['args'], ARGS)
                    self.assertEqual(single['args'], 'serial=3 cpus=1 boot-progress=3 myron-data-grow=16')
                    self.assertEqual((single['path'], single['initrd']), (dual['path'], dual['initrd']))
                    self.assertEqual(trace['args'], ARGS + ' myron-boot-trace=1')
                    self.assertEqual(tools['action'], 'tools')
                    for entry, key, value in ((single, 'args', ARGS), (dual, 'args', ARGS + ' cpus=1'),
                                              (trace, 'initrd', 'other.img'), (trace, 'args', ARGS)):
                        old = entry[key]
                        entry[key] = value
                        with self.assertRaises(ValueError):
                            module.verify_cpu_menu(menu)
                        entry[key] = old


if __name__ == '__main__':
    unittest.main()
