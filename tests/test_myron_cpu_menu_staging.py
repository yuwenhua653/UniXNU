"""Exercise the boot menu after both native passes reconstruct the same source tree."""
import importlib.util
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import tomllib
import unittest


REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / 'myron-runtime'))
from myron_cpu_menu import DUAL_ID, SINGLE_ID, add_control, verify_cpu_menu, verify_root_menu

POSTER = ' myron-poster-dir-class=1'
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


class RootPayloadMenuTests(unittest.TestCase):
    manual_args = '-v ' + ARGS.replace('boot-progress=3', 'boot-progress=2')
    probe_args = ARGS + ' myron27-dyld-startup=1 launchd_log_serial=1'

    def test_default_matches_report_and_requested_mode(self):
        menu = tomllib.loads(add_control(ROOT_MENU.replace(ARGS, self.probe_args)))
        self.assertEqual(verify_root_menu(menu, self.probe_args + POSTER, startup_probe=True)['id'], DUAL_ID)
        with self.assertRaisesRegex(ValueError, 'arguments differ'):
            verify_root_menu(menu, self.probe_args, startup_probe=True)
        with self.assertRaises(ValueError):
            verify_root_menu(menu, self.probe_args + POSTER, startup_probe=False)
        menu['boot']['default'] = SINGLE_ID
        with self.assertRaises(ValueError):
            verify_root_menu(menu, self.probe_args + POSTER, startup_probe=True)

    def test_startup_flag_must_match_even_when_menu_and_report_agree(self):
        for suffix in ('', ' myron27-dyld-startup=0',
                       ' myron27-dyld-startup=1 myron27-dyld-startup=0'):
            args = ARGS + suffix
            menu = tomllib.loads(add_control(ROOT_MENU.replace(ARGS, args)))
            with self.subTest(args=args), self.assertRaisesRegex(ValueError, 'startup flag'):
                verify_root_menu(menu, args + POSTER, startup_probe=True)
        args = self.manual_args + ' myron27-dyld-startup=1'
        menu = tomllib.loads(ROOT_MENU.replace(ARGS, args))
        with self.assertRaisesRegex(ValueError, 'startup flag'):
            verify_root_menu(menu, args, startup_probe=False)

    def test_poster_option_is_isolated_and_bounded(self):
        text = ROOT_MENU.replace(ARGS, self.probe_args)
        menu = tomllib.loads(add_control(text))
        dual, single, trace, _ = menu['entry']
        self.assertEqual(dual['args'], self.probe_args + POSTER)
        self.assertEqual(trace['args'], self.probe_args + ' myron-boot-trace=1')
        self.assertNotIn('myron-poster-dir-class', single['args'])
        for entry, changed in ((dual, self.probe_args), (dual, dual['args'] + POSTER),
                               (dual, self.probe_args + ' myron-poster-dir-class=0'),
                               (single, single['args'] + POSTER), (trace, trace['args'] + POSTER)):
            old, entry['args'] = entry['args'], changed
            with self.subTest(changed=changed), self.assertRaises(ValueError):
                verify_cpu_menu(menu)
            entry['args'] = old
        for suffix in (POSTER, ' myron-poster-dir-class', ' myron-poster-dir-class=0'):
            with self.subTest(suffix=suffix), self.assertRaises(ValueError):
                add_control(ROOT_MENU.replace(ARGS, self.probe_args + suffix))
        full = (self.probe_args + ' filler=').ljust(1000 - len(POSTER), 'x')
        verify_cpu_menu(tomllib.loads(add_control(ROOT_MENU.replace(ARGS, full))))
        with self.assertRaisesRegex(ValueError, 'payload limit'):
            add_control(ROOT_MENU.replace(ARGS, full + 'x'))

    @unittest.skipUnless(shutil.which('mcopy') and shutil.which('mformat') and shutil.which('mtype'),
                         'FAT readback requires mtools')
    def test_readback_from_boot_volume(self):
        sys.path.insert(0, str(REPO / 'scripts'))
        self.addCleanup(sys.path.remove, str(REPO / 'scripts'))
        from unixnu.payload import write_volume

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            stage = root / 'stage'
            config = stage / 'EFI/UniXNU/unixnu.toml'
            config.parent.mkdir(parents=True)
            image = root / 'payload.img'
            for probe, args in ((False, self.manual_args), (True, self.probe_args)):
                with self.subTest(startup_probe=probe):
                    text = ROOT_MENU.replace(ARGS, args)
                    config.write_text(add_control(text) if probe else text)
                    write_volume(stage, image, 'MYRON', 88)
                    raw = subprocess.check_output(['mtype', '-i', image, '::/EFI/UniXNU/unixnu.toml'])
                    expected = args + POSTER if probe else args
                    entry = verify_root_menu(tomllib.loads(raw.decode()), expected, startup_probe=probe)
                    self.assertEqual(entry['id'], DUAL_ID if probe else 'myron27-kernel')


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
                    dual, single, trace, tools = menu['entry']
                    self.assertEqual(menu['boot'], dict(timeout=5, default=dual['id'], rotate=0))
                    self.assertEqual(dual['args'], ARGS + POSTER)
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
