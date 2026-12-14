#!/usr/bin/env python3
"""Finish this run's fully qualified native payload with the proven Linux firmware."""
import argparse
import copy
import hashlib
import importlib.util
import json
import os
import shutil
from pathlib import Path
import subprocess
import sys
import time
import tomllib
import zlib

# Validate the input with this assembler's contract, including when the native
# producer checkout stages a copy of the older verifier in the device tree.
from myron_continuous_contract import (BUFFER_TRACE_SYMBOLS, DISPLAY_ARGUMENTS, kernel_definitions,
    require_buffer_trace, require_exit_trace, require_lockdown_state, require_cpu_display,
    require_scanout_handoff)

p=argparse.ArgumentParser(description=__doc__)
for n in ('base','work','output','clang-bin','qemu'):p.add_argument('--'+n,type=Path,required=True)
p.add_argument("--source-repo", type=Path, help="Exact pinned source checkout for a previously qualified native artifact")
p.add_argument("--producer-run", help="Original artifact-producing run; requires --source-repo")
a=p.parse_args()
if bool(a.source_repo) != bool(a.producer_run): p.error("Recovery requires both source checkout and producer run")
for k,v in vars(a).items():
    if isinstance(v,Path):setattr(a,k,v.resolve())
repo=a.source_repo or Path(__file__).resolve().parent
historical = a.source_repo is not None and not (repo/'myron-runtime/myron-scanout-handoff.patch').is_file()
spec=importlib.util.spec_from_file_location('boot_only',repo/'myron27-boot-only.py')
bp=importlib.util.module_from_spec(spec);spec.loader.exec_module(bp)
need,sha,save=bp.need,bp.sha,bp.save
need(not a.work.exists() and not a.output.exists(),'Use fresh work/output directories')
a.work.mkdir(parents=True);start=time.monotonic()
producer=bp.read_json(a.base/'producer.json')
commit=subprocess.check_output(['git','-C',str(repo),'rev-parse','HEAD'],text=True).strip()
need(producer['source_commit']==commit,'Payload must come from this exact checked-out source commit')
if a.source_repo is None: need(commit==os.environ['GITHUB_SHA'],'Source differs from workflow commit')
need(producer['run_id']==(a.producer_run or os.environ['GITHUB_RUN_ID']),'Payload producer run differs')
need(producer['source_delta_sha256']==sha((repo/'myron27-storage-delta.json').read_bytes()),'Native source snapshot differs')
mraw=(a.base/'deployment.json').read_bytes();raw=(a.base/'root-startup.img').read_bytes()
need(sha(mraw)==producer['manifest_sha256'] and sha(raw)==producer['boot_sha256'],'Native artifact transport differs')
m=json.loads(mraw)
need('entry_observer' not in m,'Terminal entry probe must not be used as continuous input')
for n,size,digest in (
 ('root-container.raw',15092154368,'7d3b1200d14e4f27f12ef1680184033b0f95035475635f57c5b4130c28cdb81c'),
 ('policy-carrier.bin',117911552,'4e733b6230b29d409860a0d2cd8d05d23a60ab9b54ab6cb1662c777a4205da16')):
    need(m['files'][n]==dict(bytes=size,sha256=digest),'Installed root/policy identity changed')
r=m['image_reports']['root-startup.img']
need(len(raw)==bp.BOOT_BYTES and m['files']['root-startup.img']==dict(bytes=len(raw),sha256=sha(raw)),'Native image mismatch')
need(r['fat_offset']==bp.FAT_OFFSET and sha(raw[4096:bp.FD_OFFSET])==r['shim_sha256'],'Native image layout/shim differs')
need(sha(raw[bp.FD_OFFSET:bp.FAT_OFFSET])==r['fd_sha256'] and sha(raw[bp.FAT_OFFSET:])==r['payload_sha256'],'Native FD/FAT mismatch')
env=dict(os.environ,CLANG_BIN=str(a.clang_bin)+'/',PATH=str(a.clang_bin)+os.pathsep+os.environ['PATH'])
subprocess.run([sys.executable,str(repo/'myron27-build.py'),'--source-only'],env=env,check=True)
device=Path(os.environ['RUNNER_TEMP'])/'myron-iphone27/device/myron27';sys.path.insert(0,str(device))
# Reuse the qualified #213 kernel/FAT. The historical checkout still supplies
# all payload and board sources; apply the same menu delta as a fresh producer.
if a.source_repo is not None and commit == '682d1f2bb9d4b176a0fe5f40dec947536b036796':
    sys.path.insert(0, str(Path(__file__).resolve().parent/'myron-runtime'))
    from compute_profile import stage_menu_firmware
    sys.path.pop(0)
    stage_menu_firmware(device)
from prepare_firmware_source import prepare
from prepare_loader import prepare as loader
up=a.work/'upstream'
bp.checkout('https://github.com/UniXNU/UniXNU.git','04573c510c5fd4892ca6948739389141cc9e05f5',up)
bp.checkout('https://github.com/UniXNU/DarwinBoot.git','3c75734014cdab0acd9541e88057b7606ee7ae08',up/'drivers/DarwinBoot')
payload=a.work/'payload';payload.mkdir();fat=raw[bp.FAT_OFFSET:];(payload/'payload.img').write_bytes(fat)
def read(name):return subprocess.check_output(['mtype','-i',str(payload/'payload.img'),'::/EFI/UniXNU/'+name])
hashes=r['embedded_files']
has_metal='EFI/UniXNU/Payloads/kernel.macho.gpuaddon' in hashes
need(set(hashes)=={'EFI/UniXNU/Payloads/'+n for n in ('kernel.macho','kernel.macho.adt','kernel.macho.trustcache','scratch-data.img')+(('kernel.macho.gpuaddon',) if has_metal else ())},'Unexpected payload inventory')
for name,digest in hashes.items():need(sha(read(name[len('EFI/UniXNU/'):]))==digest,'Embedded file mismatch '+name)
setup_capacity = None
if not historical or (repo/'myron-setup-data.patch').exists():
    from prepare_data_volume import check_setup_seed
    setup_capacity = check_setup_seed(read('Payloads/scratch-data.img'))
from payload_adt import parse as parse_adt
embedded_adt=parse_adt(read('Payloads/kernel.macho.adt'))
chosen=embedded_adt['/device-tree/chosen']
board=tomllib.loads((device/'board.toml').read_text())
board_adt=board['adt']
gop_mode={'display-scale':3,'display-rotation':0}
if historical:
    # Historical recovery verifies the display declarations of its own pinned board.
    board_words=board_adt['chosen']['u32']
    gop_mode={key:board_words[key] for key in gop_mode if key in board_words}
for key,expected in gop_mode.items():
    need(chosen.get(key)==expected.to_bytes(4,'little'),'Embedded /chosen/'+key+' differs from the myron GOP mode')
product=embedded_adt.get('/device-tree/product',{})
if not historical or 'product' in board_adt:
    phone_strings={'product-name':'iPhone 11','product-description':'iPhone 11',
                  'artwork-device-idiom':'phone','compatible-device-fallback':'iPhone11,8'}
    phone_words={'artwork-scale-factor':2,'artwork-device-subtype':1792,'thin-bezel':1}
    if historical:
        phone_strings=board_adt['product']['string']
        phone_words=board_adt['product']['u32']
    elif a.source_repo is not None:
        # A resumed artifact must match its original producer's board.
        phone_words=board_adt['product']['u32']
        # A retained producer may predate the four CoreUI resource strings.
        for key,value in board_adt['product']['string'].items():
            phone_strings.setdefault(key,value)
    else:
        phone_strings.update({
            'graphics-featureset-class':'APPLE6',
            'graphics-featureset-fallbacks':'APPLE5:APPLE4:APPLE3:APPLE3v1:APPLE2:APPLE1:GLES2,0',
            'artwork-dynamic-displaymode':'0',
            'artwork-display-gamut':'sRGB',
        })
    for key,value in phone_strings.items():
        need(product.get(key)==value.encode()+bytes(1),'Embedded /product/'+key+' differs from reviewed myron UI profile')
    for key,value in phone_words.items():
        need(product.get(key)==value.to_bytes(4,'little'),'Embedded /product/'+key+' differs from reviewed myron UI profile')
buttons=embedded_adt.get('/device-tree/buttons',{})
if not historical or 'buttons' in board_adt:
    for key,value in {'compatible':b'buttons\0','device_type':b'buttons\0',
                      'button-names':b'hold\0voldown\0volup\0','home-button-type':(2).to_bytes(4,'little')}.items():
        need(buttons.get(key)==value,'Embedded /buttons/'+key+' differs from the myron hardware')
from kernel_transport import unpack
kernel_file=read('Payloads/kernel.macho');kernel=unpack(kernel_file);definitions=kernel_definitions(kernel)
metal=None
if has_metal:
    from metal_payload import final_contract
    from prepare_metal_sidecars import modules,ORIGINAL_MODULES,verify_owner_policy
    contract=json.loads((device/'metal-addon-contract.json').read_text())
    addon=read('Payloads/kernel.macho.gpuaddon');trust=read('Payloads/kernel.macho.trustcache')
    need(dict(bytes=len(addon),sha256=sha(addon))==contract['outputs']['gpuaddon.bin'],'GPU addon identity differs')
    need(dict(bytes=len(trust),sha256=sha(trust))==contract['outputs']['kernel.macho.trustcache'],'GPU owner trust differs')
    verify_owner_policy(trust,contract['owner_cdhashes'])
    need(tuple(map(sha,modules(trust)[1:]))==ORIGINAL_MODULES,'Original Apple trust modules differ')
    need(embedded_adt['/device-tree/chosen/memory-map'].get('GpuAddon')==bytes(16),'GPU addon handoff slot missing')
    logical=a.work/'logical-kernel.macho';logical.write_bytes(kernel)
    binding=final_contract(logical,contract)
    metal=dict(addon_bytes=len(addon),addon_sha256=sha(addon),trust_sha256=sha(trust),component=contract['component'],
        final_kernel=binding,contract_sha256=sha((device/'metal-addon-contract.json').read_bytes()),
        original_modules_unchanged=True,data_seed_modified=False,runtime_installed=False,hardware_tested=False)

required={'_boot_progress_init','_boot_progress_stage','_boot_progress_bind','_boot_progress_putc','_myron_boot_progress_state'} | BUFFER_TRACE_SYMBOLS
if (device/'touch/iphone12-1-hid-24A446.json').is_file():
    required |= {'_myron_touch_start', '_myron_publish_digitizer', '_myron_touch_read_contacts',
                 '__ZTV14MyronDigitizer'}
if (device/'touch/MyronPowerHardware.h').is_file():
    required |= {'_myron_publish_power_key', '_myron_data_store_open', '_myron_data_store_read',
                 '_myron_data_store_write', '_myron_data_store_sync'}
if (device/'touch/MyronSE19Bus.h').is_file():
    required |= {'_geni_spi_read_info', '_geni_spi_transfer'}
need(required<=definitions.keys(),f'Continuous recorder missing from final prelinked kernel: {sorted(required-definitions.keys())}')
buffer_definitions=require_buffer_trace(kernel)
exit_trace_definitions=require_exit_trace(kernel)
lockdown_state_definitions=require_lockdown_state(kernel)
display_definitions=require_cpu_display(kernel)
from audit_amfi_stack import require_final as require_amfi_stack
amfi_stack_binding=require_amfi_stack(kernel,definitions)
need(b'MYRON iOS27 - CONTINUOUS XNU BOOT' in kernel,'Wrong final recorder implementation')
menu=tomllib.loads(read('unixnu.toml').decode());entries=[e for e in menu['entry'] if e['id']==menu['boot']['default']]
need(len(entries)==1, 'Menu has no unique default')
args = entries[0]['args'].split()
cpu_menu = any(entry.get('id') == 'myron27-single-cpu' for entry in menu['entry'])
dual_trace = any(entry.get('id') == 'myron27-dual-trace' for entry in menu['entry'])
smp_irq = (repo/'myron-runtime/myron-smp-irq.patch').is_file()
if a.source_repo is None:
    need(dual_trace, 'Dual CPU trace entry missing from native FAT')
if smp_irq:
    need(dual_trace and '__ZN6ArmCpu9handleIpiEy' in definitions,
         'Native kernel lacks the dual-core IPI dispatcher or its boot menu')
if dual_trace:
    expected_default = 'myron27-startup-probe' if smp_irq else 'myron27-single-cpu'
    need(menu['boot']['default'] == expected_default, 'CPU default differs from the native source')
    need(b'[myron home] bottom_starts=' in kernel and bytes.fromhex('8505093009e909ea0940') in kernel,
         'Home swipe recorder or Consumer Menu descriptor missing from the compiled digitizer')
scanout_handoff = {}
graphical_stage_caption = (repo/'myron-runtime/myron-logo-handoff.patch').is_file()
if graphical_stage_caption:
    need(dual_trace and cpu_menu, 'Graphical boot stages require the qualified dual-core menu')
if cpu_menu:
    if not historical:
        scanout_handoff = require_scanout_handoff(definitions, stage_caption=graphical_stage_caption)
    from myron_cpu_menu import verify_cpu_menu
    verify_cpu_menu(menu)
else:
    need(historical and 'myron-boot-trace=1' not in args, 'CPU selection menu is missing')
    need(menu['boot']['timeout']==(0 if 'boot-progress=3' in args else -1) and menu['boot']['rotate']==0,'Menu timeout differs from the selected boot mode')
e=entries[0]
need(e['type']=='xnu' and e['path']=='Payloads/kernel.macho' and e['initrd']=='Payloads/scratch-data.img','Unexpected boot entry')
args=e['args'].split()
need(('myron-gpu-metal=1' in args)==has_metal,'Metal activation must match the verified addon')
if not historical or 'boot-progress=3' in args:
    need(args.count('boot-progress=3')==1 and '-v' not in args and 'boot-progress=2' not in args,
         'Normal boot must select the graphical recorder without verbose console')
    import re
    artwork=(device/'package/MyronBootLogo.h').read_text().split('myron_logo_spans[128][4] = {',1)[1].split('};',1)[0]
    mask=bytes(map(int,re.findall(r'\d+',artwork)))
    need(len(mask)==512 and mask in kernel,'Final kernel is missing graphical boot artwork')
else:
    need('boot-progress=2' in args,'Historical recorder argument missing')
need({'myron27-dyld-startup=1','launchd_log_serial=1','log=1'}<=set(args),'Continuous startup arguments missing')
compute_profile = int(board['payload']['adt']['owned_memory_size'], 0) == 0x100000000
if compute_profile:
    expected_cpu_args = {'cpus=1'} if dual_trace and not smp_irq else {'cpus=2','sheng-smp=1','armcpu-self-ipi=1'}
    cpu_args = [token for token in args if token.split('=', 1)[0] in
                {'cpus','cpumask','sheng-smp','sheng-smp-gic','armcpu-self-ipi','armcpu-spi-ipi','armcpu-skip-gic'}]
    need(sorted(cpu_args) == sorted(expected_cpu_args), 'Wrong CPU startup/interrupt policy in final FAT')
    for key, value in [('dram-base', 0x8c0000000), ('dram-size', 0x102000000), ('darwinboot-memory-size', 0x100000000)]:
        need(chosen.get(key) == value.to_bytes(8,'little'), 'Wrong RAM geometry in final FAT: '+key)
    need('_myron_compute_snapshot' in definitions, 'Final kernel lacks the myron RAM/CPU observer')
else:
    need(historical and args.count('cpus=1') == 1, 'Historical CPU profile requires exact recovery sources')
need(DISPLAY_ARGUMENTS<=set(e['args'].split()),'Continuous CPU-display arguments missing')
h=lambda n:hashes['EFI/UniXNU/Payloads/'+n]
header=(f'#define MYRON_KERNEL_FAT_BYTES 0x{len(fat):x}ULL\n#define MYRON_KERNEL_FAT_CRC32 0x{zlib.crc32(fat):08x}U\n'
        f'#define MYRON_KERNEL_FAT_SHA256 "{sha(fat)}"\n#define MYRON_R46_KERNEL_SHA256 "{sha(kernel)}"\n')
(payload/'KernelPayloadExpected.h').write_text(header)
proof=dict(result='passed',bytes=len(fat),sha256=sha(fat),crc32=f'{zlib.crc32(fat):08x}',transport_header_sha256=sha(header.encode()),
    kernel_sha256=sha(kernel),kernel_transport_sha256=sha(kernel_file),kernel_transport_bytes=len(kernel_file),adt_sha256=h('kernel.macho.adt'),kernel_args=e['args'],root_volume_enabled=True,
    boot_assets=dict(initrd=e['initrd'],data_sha256=h('scratch-data.img'),trust_bundle_sha256=h('kernel.macho.trustcache'),dyld_startup_probe_enabled=True,metal_addon=metal),
    producer=producer,amfi_stack_binding=amfi_stack_binding,phone_tested=False)
if setup_capacity is not None:
    proof['boot_assets']['data_logical_bytes'] = setup_capacity
save(payload/'payload.json',proof)
prepare(a.work/'mu')
subprocess.run(['make','-C',str(a.work/'mu/Mu_Basecore/BaseTools/Source/C'),'-j4','CLANG=1','CC=clang','CXX=clang++'],env=env,check=True)
loader(up/'drivers/DarwinBoot',a.work/'loader-source')
def run(script,*args):subprocess.run([sys.executable,str(device/script),*map(str,args)],env=env,check=True)
run('tests/test_handoff_qemu.py','--clang',a.clang_bin/'clang','--qemu',a.qemu,'--edk2',a.work/'mu/Mu_Basecore','--out',a.work/'capsule-test')
run('tests/check_root_handoff.py','--edk2',a.work/'mu/Mu_Basecore','--upstream',up,'--staged',a.work/'loader-source','--payload',payload,'--out',a.work/'root-handoff','--cc',a.clang_bin/'clang')
run('build_firmware.py','--mu',a.work/'mu','--upstream',up,'--staged',a.work/'loader-source','--clang-bin',a.clang_bin,'--payload',payload,'--out',a.work/'firmware')
run('tests/verify_firmware.py','--build',a.work/'firmware','--mu',a.work/'mu','--staged',a.work/'loader-source','--qemu-test',a.work/'capsule-test','--out',a.work/'firmware/firmware-verification.json')
fv=bp.read_json(a.work/'firmware/firmware-verification.json');fw=bp.read_json(a.work/'firmware/firmware-build.json');host=bp.read_json(a.work/'root-handoff/report.json')
if a.source_repo is None or (repo/'myron-runtime/myron-stock-display.patch').is_file():
    display_source = 'Library/MyronPlatformSecLib/StockDisplay.c'
    need(fw['board_source_hashes'].get(display_source) ==
         '4ce3b5186c758202d99c4cfe05fa7997af397ced04161cece29f939c75afa3a9',
         'Compiled SEC board sources differ from the reviewed stock display handoff')
menu_stages = fw.get('menu_dispatch_stages', [])
if a.source_repo is None or (device/'myron-menu-dispatch.patch').is_file():
    need(menu_stages == ['M1 Entry selected','M2 Device tree','M3 Reading initrd','M4 DarwinBoot'],
         'Compiled firmware lacks myron menu dispatch stages')
    menu_src = a.work/'firmware/package/UniXNUPkg/Library/UniXNULib/Menu.c'
    gop_src = a.work/'firmware/board-package/myronPkg/Drivers/MyronFdtGopDxe/MyronFdtGopDxe.c'
    need(sha(menu_src.read_bytes()) == fw['package_changes']['UniXNUPkg/Library/UniXNULib/Menu.c'] and
         sha(gop_src.read_bytes()) == fw['board_source_hashes']['Drivers/MyronFdtGopDxe/MyronFdtGopDxe.c'],
         'Boot menu regression inputs differ from compiled firmware sources')
    subprocess.run([sys.executable, str(Path(__file__).resolve().parent/'tests/test_myron_menu_dispatch.py'),
                    str(menu_src), str(gop_src)], check=True)
need(fv['result']==fw['result']==host['result']=='passed','Incomplete qualification')
need(fv['full_fd_unpacked'] and fv['actual_compile_commands_checked']>=400 and fv['efi_capsule_matches_qemu_executed_bytes'],'Incomplete FD verification')
need(fw['payload']==proof and host['kernel_sha256']==sha(kernel) and host['fat_sha256']==sha(fat),'Build/qualification payload mismatch')
need(host['root_sidecars_checked'] and host['root_sidecar_failure_cases']==12 and host['byte_equality_at_handoff'],'Incomplete root handoff test')
need(fw['source_stage']['driver_staged_sha256']==host['driver_sha256'] and fw['source_stage']['stream_source_sha256']==host['stream_source_sha256'],'Loader source mismatch')
if compute_profile:
    from firmware_memory_contract import EXPECTED
    for name in bp.PUBLISHERS:
        need(fw['board_source_hashes'][name] == EXPECTED[name], 'Unexpected 4 GiB memory publisher: '+name)
    need(host['owned_memory_bytes'] == fw['source_stage']['owned_memory_bytes'] == 0x100000000 and
         host['memory']['window_bytes'] == 0x102000000, 'Final loader did not exercise the 4 GiB handoff')
else:
    for name,digest in bp.PUBLISHERS.items():need(fw['board_source_hashes'][name]==digest,'Memory publisher changed')
if 'boot-progress=3' in args:
    if (device/'touch/MyronFirmwareTouch.h').is_file():
        for header in ('MyronFirmwareTouch.h', 'MyronTouchPower.h'):
            need(fw['board_source_hashes']['Library/MyronBootManagerLib/'+header]==sha((device/'touch'/header).read_bytes()),
                 'Wrong early touch power source: '+header)
    built=a.work/'firmware/Build/myronPkg/RELEASE_CLANGPDB/AARCH64'
    for module in ('DarwinBoot.efi','MyronFdtGopDxe.efi'):
        need(mask in (built/module).read_bytes(),'Firmware artwork missing from '+module)
fd=(a.work/'firmware/Build/myronPkg/RELEASE_CLANGPDB/FV/SILICIUM_UEFI.fd').read_bytes()
need(len(fd)==bp.FD_BYTES and sha(fd)==fv['fd_sha256']==fw['fd_sha256'],'Firmware mismatch')
image=raw[:bp.FD_OFFSET]+fd+fat
need(len(image)==len(raw) and image[:bp.FD_OFFSET]==raw[:bp.FD_OFFSET] and image[bp.FAT_OFFSET:]==raw[bp.FAT_OFFSET:],'Non-FD bytes changed')
a.output.mkdir();(a.output/'root-startup.img').write_bytes(image)
report=dict(result='passed',kind='continuous-xnu-source-boot',producer=producer,assembly_commit=os.environ['GITHUB_SHA'],assembly_run=os.environ['GITHUB_RUN_ID'],intentional_stop=False,
    chosen_display_mode=gop_mode,home_button_type=int.from_bytes(buttons['home-button-type'],'little') if 'home-button-type' in buttons else None,
    display_definitions=display_definitions,display_arguments=sorted(DISPLAY_ARGUMENTS),display_runtime_qualified=False,
    required_symbols=sorted(required),buffer_trace_definitions=buffer_definitions,exit_trace_definitions=exit_trace_definitions,lockdown_state_definitions=lockdown_state_definitions,kernel_sha256=sha(kernel),firmware_verification=fv,root_handoff=host,
    menu_dispatch_stages=menu_stages,graphical_stage_caption=graphical_stage_caption,cpu_control_menu=cpu_menu,dual_cpu_trace_menu=dual_trace,dual_cpu_irq_fix=smp_irq,scanout_handoff_definitions=scanout_handoff,
    boot_sha256=sha(image),elapsed_seconds=round(time.monotonic()-start,1),root_install_reusable=True,phone_tested=False,desktop_reached=False)
save(a.output/'continuous-report.json',report)
m=copy.deepcopy(m);m['files']['root-startup.img']=dict(bytes=len(image),sha256=sha(image))
r=m['image_reports']['root-startup.img'];r.update(sha256=sha(image),fd_sha256=sha(fd),firmware_report_sha256=sha((a.output/'continuous-report.json').read_bytes()),firmware_report_scope='continuous-xnu-linux-firmware')
m['continuous_boot']=dict(intentional_stop=False,kernel_sha256=sha(kernel),source_commit=commit)
save(a.output/'deployment.json',m)
from myron_read_log import window as log_window
first=log_window(m)
reader_files=('myron_read_log.py','device_layout.py','READ-IOS27-LOG.cmd','LOG-CAPTURE.md')
for name in reader_files:shutil.copyfile(device/name,a.output/name)
save(a.output/'persistent-log.json',dict(format=1,source_commit=commit,writer='SHLOG001-v5-myron-1',
    first_lba=first,blocks=128,block_bytes=4096,partition='unixnu',
    carrier_gap_bytes=(first-m['layout']['first'])*4096-m['geometry']['carrierOffset']-m['geometry']['carrierCapacity'],
    root_install_reusable=True,phone_tested=False,
    files={name:sha((a.output/name).read_bytes()) for name in reader_files}))
print('PASS: continuous source kernel with Linux firmware; phone/desktop execution remains unverified')


