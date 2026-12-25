#!/usr/bin/env python3
import argparse,json,os,subprocess,tempfile,tomllib
import ui_seed
from pathlib import Path
p=argparse.ArgumentParser();p.add_argument('--device',type=Path,required=True);p.add_argument('--ramblock',type=Path,required=True);p.add_argument('--cxx',default='c++');p.add_argument('--output',type=Path);a=p.parse_args()
here=Path(__file__).resolve().parent;device=a.device.resolve();ufs=device.parent/'sm8850/drivers/NativeUfs'
subprocess.run([__import__('sys').executable,str(here/'test_buttons.py'),'--cxx',a.cxx],check=True)
subprocess.run([__import__('sys').executable,str(here/'test_power.py'),'--cxx',a.cxx],check=True)
subprocess.run([__import__('sys').executable,str(here/'test_data_start.py'),
                '--device',str(device),'--ramblock',str(a.ramblock),'--cxx',a.cxx],check=True)
subprocess.run([__import__('sys').executable,str(here/'test_data_dyld.py'),
                '--device',str(device),'--cc',a.cxx],check=True)
subprocess.run([a.cxx,'-std=c++17','-Wall','-Wextra','-Werror','-fsanitize=undefined',
                '-I',str(device/'touch'),str(here/'test_myron_gauge.cpp'),'-o',str(device/'test-gauge')],check=True)
subprocess.run([str(device/'test-gauge')],check=True)
subprocess.run(['cc','-std=c11','-Wall','-Wextra','-Werror','-fsanitize=undefined',
                str(here.parent/'tests/test_myron_wlan_assoc.c'),'-o',str(device/'test-wlan-assoc')],check=True)
subprocess.run([str(device/'test-wlan-assoc')],check=True)
wlan = device/'wlan'
tests = here.parent/'tests'
for command in (
    [here/'test_wlan_loader.py', '--device', device, '--cxx', a.cxx],
    [tests/'test_myron_wlan_apple.py', '--peach', wlan/'vendor/wcn7860'],
    [tests/'test_myron_wlan_retire.py', '--main', wlan/'myron_wifi.c'],
    [tests/'test_myron_wlan_worker.py', '--wlan', wlan],
    [tests/'test_myron_wlan_data.py', '--peach', wlan/'vendor/wcn7860'],
    [tests/'test_myron_wlan_limits.py', '--main', wlan/'myron_wifi.c'],
    [tests/'test_myron_wlan_registration.py', '--src', wlan/'MyronWlanHost.cpp', '--cxx', a.cxx],
    [tests/'test_myron_wlan_state.py', '--main', wlan/'myron_wifi.c', '--peach', wlan/'vendor/wcn7860'],
    [tests/'test_myron_wlan_domain.py', '--domain', wlan/'MyronWlanDomain.h'],
):
    subprocess.run([__import__('sys').executable, *command], check=True)
subprocess.run([__import__('sys').executable,str(here/'test_myron_battery.py'),
                '--device',str(device),'--cxx',a.cxx],check=True)
subprocess.run(['cc','-std=c11','-Wall','-Wextra','-Werror','-fsanitize=undefined',str(here/'test_apfs_growth.c'),'-o',str(device/'test-apfs-growth')],check=True)
subprocess.run([str(device/'test-apfs-growth')],check=True)
subprocess.run([__import__('sys').executable,str(here/'test_data_helper_launch.py')],check=True)
subprocess.run([__import__('sys').executable,str(here/'test_gpu_addon_mount.py')],check=True)
subprocess.run([__import__('sys').executable,str(here/'test_data_earlyboot.py')],check=True)
for test in ('test_myron_data_export.py','test_myron_data_growth.py'):
 subprocess.run([__import__('sys').executable,str(here.parent/'tests'/test),
                 '--reader-directory',str(device)],check=True)
subprocess.run([__import__('sys').executable,str(here.parent/'tests/test_myron_log_worker.py'),
                '--device',str(device),'--cc',a.cxx],check=True)
with tempfile.TemporaryDirectory() as tmp:
 for name in ('test_runtime','test_store','test_data_growth','test_data_migration','test_data_capacity'):
  exe=Path(tmp)/name
  subprocess.run([a.cxx,'-std=c++17','-Wall','-Wextra','-Werror','-fsanitize=address,undefined','-fno-sanitize-recover=all',
   '-I',here,'-I',here.parent/'myron-touch','-I',a.ramblock.resolve(),'-I',ufs,here/(name+'.cpp'),'-o',exe],check=True)
  subprocess.run([exe],check=True,env=dict(os.environ,ASAN_OPTIONS='detect_leaks=0'))
with tempfile.TemporaryDirectory() as tmp:
 root=Path(tmp)
 for name in ui_seed.PATHS:
  file=root/name;file.parent.mkdir(parents=True,exist_ok=True);file.write_bytes(b'stale')
 keep=root/'mobile/Library/Preferences/com.apple.springboard.plist';keep.write_bytes(b'keep')
 # APFS host may be case-insensitive: MobileGestalt/mobilegestalt can name
 # the same inode; the iOS seed may be case-sensitive. Test both correctly.
 distinct={(os.stat(root/name).st_dev,os.stat(root/name).st_ino) for name in ui_seed.PATHS}
 assert len(ui_seed.clear(root))==len(distinct) and keep.read_bytes()==b'keep'
 assert not ui_seed.clear(root)
 (root/ui_seed.PATHS[1]).symlink_to(keep)
 try:ui_seed.clear(root)
 except ValueError:pass
 else:raise AssertionError('Symlink cache accepted')
board=tomllib.loads((device/'board.toml').read_text())
assert board['adt']['chosen']['u32']['display-scale']==3
assert board['adt']['product']['u32']['artwork-scale-factor']==2
assert board['adt']['product']['u32']['artwork-device-subtype']==1792
assert board['adt']['product']['string']['compatible-device-fallback']=='iPhone11,8'
subprocess.run([__import__('sys').executable,str(here.parent/'tests/test_myron_wallpaper_catalog.py')],check=True)
subprocess.run([__import__('sys').executable,str(here.parent/'tests/test_myron_wallpaper_overlay.py')],check=True)
subprocess.run([__import__('sys').executable,str(here.parent/'tests/test_myron_poster_attributes.py'),
                '--device',str(device)],check=True)
report=dict(host_passed=True,hardware_tested=False,tests=['bounded UFS ranges and failure closure','durable overlay reopen and seed mismatch','16 GiB disjoint migration geometry and seed identity','pre-mount migration: all injected I/O failures, retries and fail-closed selection','actual RamBlock start: immutable seed hash and 1/16 GiB publication','post-mount dyld gate: baseline 16 GiB rejection and 280 corrected startup scenarios','16 GiB store selection, boundary I/O and allocation/metadata failure refusal','power debounce, boot-held suppression and read timeout','3x presentation and N104 default wallpaper catalog','7565 two-layer PNG overlay validation and failure recovery'],physical_framebuffer_changed=False)
if a.output:a.output.write_text(json.dumps(report,indent=2)+'\n')
print('PASS: Data geometry, actual store callbacks, overlay reopen, PMIC debounce; hardware untested')
