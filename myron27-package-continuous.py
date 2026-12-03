#!/usr/bin/env python3
"""Package a qualified continuous candidate with the existing Android restore guards."""
import argparse
import hashlib
import importlib.util
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import zipfile

p=argparse.ArgumentParser(description=__doc__)
p.add_argument('--candidate',type=Path,required=True);p.add_argument('--run',type=int,required=True);p.add_argument('--output',type=Path,required=True)
a=p.parse_args();source=Path(__file__).resolve().parent/'myron-device-test'
sys.path.insert(0,str(source));import myron_boot_update as old
sha=lambda x:hashlib.sha256(x).hexdigest()
mraw=(a.candidate/'deployment.json').read_bytes();m=json.loads(mraw)
r=json.loads((a.candidate/'continuous-report.json').read_text());image=(a.candidate/'root-startup.img').read_bytes()
from myron_continuous_contract import DISPLAY_SYMBOLS,DISPLAY_ARGUMENTS
assert all(r['display_definitions'].get(name) for name in DISPLAY_SYMBOLS)
assert set(r['display_arguments'])==DISPLAY_ARGUMENTS and r['display_runtime_qualified'] is False
display_delta=json.loads((Path(__file__).resolve().parent/'myron27-display-delta.json').read_text())
display_license=display_delta['files']['device/myron27/display/LICENSE']
assert sha(display_license['content'].encode())==display_license['sha256']
assert r['result']=='passed' and r['kind']=='continuous-xnu-source-boot' and r['intentional_stop'] is False
assert m['continuous_boot']['intentional_stop'] is False and 'entry_observer' not in m
assert sha(image)==r['boot_sha256']==m['files']['root-startup.img']['sha256']
assert len(image)==old.BOOT_BYTES==m['files']['root-startup.img']['bytes']
assert r['root_handoff']['result']==r['firmware_verification']['result']=='passed'
assert r['root_handoff']['kernel_sha256']==r['kernel_sha256']==m['continuous_boot']['kernel_sha256']
assert r['assembly_run']==str(a.run) and r['root_install_reusable'] is True
for name,descriptor in old.RETAINED.items():assert m['files'][name]==descriptor
# Bind the recovery reader to the same checked deployment and log window.
log_report=json.loads((a.candidate/'persistent-log.json').read_text())
log_files=('myron_read_log.py','device_layout.py','READ-IOS27-LOG.cmd','LOG-CAPTURE.md')
assert log_report['format']==1 and log_report['writer']=='SHLOG001-v5-myron-1'
assert log_report['source_commit']==m['continuous_boot']['source_commit']
assert log_report['partition']=='unixnu' and log_report['blocks']==128 and log_report['block_bytes']==4096
assert set(log_report['files'])==set(log_files)
for name in log_files:assert sha((a.candidate/name).read_bytes())==log_report['files'][name]
spec=importlib.util.spec_from_file_location('checked_log_reader',a.candidate/'myron_read_log.py')
reader=importlib.util.module_from_spec(spec);spec.loader.exec_module(reader)
assert log_report['first_lba']==reader.window(m)
assert log_report['carrier_gap_bytes']==(log_report['first_lba']-m['layout']['first'])*4096-m['geometry']['carrierOffset']-m['geometry']['carrierCapacity']
log_symbols={'_myron_boot_log_snapshot','_myron_log_state','_myron_log_rounds','_myron_log_errors','_myron_log_first_lba'}
assert all(r['buffer_trace_definitions'].get(name) for name in log_symbols)
log_folder='log-capture-'+str(a.run)
log_menu='\n'.join([
    '@echo off','setlocal',
    'pushd "%~dp0'+log_folder+'"',
    'if errorlevel 1 (','  echo Log reader directory missing. Extract the complete package.','  pause','  exit /b 1',')',
    'call READ-IOS27-LOG.cmd','popd',''])
code=(source/'myron_boot_update.py').read_text()
for before,after in [('RUN = '+str(old.RUN),'RUN = '+str(a.run)),(old.MANIFEST_SHA,sha(mraw)),(old.BOOT_SHA,sha(image))]:
    assert code.count(before)==1;code=code.replace(before,after)
code=code.replace('Record the last B001-B017 / B0FF / 2700-2704 phase, text or coloured lines.',
                  'If the Apple logo persists, collect the existing recovery log before booting iOS again.')
folder='continuous-boot-'+str(a.run)
menu=(source/'UPDATE-BOOT.cmd').read_text().replace('boot-update-'+str(old.RUN),folder).replace(str(old.RUN),str(a.run)).replace('Linux/Clang 18 boot comparison','continuous XNU boot').replace('START-IOS27-LINUX-README-CN.txt','START-IOS27-CONTINUOUS-README-CN.txt')
handoff = r['root_handoff']
dual_trace = r.get('dual_cpu_trace_menu', False)
dual_irq_fix = r.get('dual_cpu_irq_fix', False)
if handoff.get('owned_memory_bytes') == 0x100000000:
    assert handoff['memory']['window_bytes'] == 0x102000000
    args = handoff['kernel_args'].split()
    if dual_trace and not dual_irq_fix:
        assert [arg for arg in args if arg.startswith(('cpus=', 'sheng-smp=', 'armcpu-self-ipi='))] == ['cpus=1']
        notes = '默认使用 4 GiB 单核。从竖屏底边中间向上滑约一个指宽再松手，可以测试返回主屏幕。\n'
    else:
        assert {'cpus=2', 'sheng-smp=1', 'armcpu-self-ipi=1'} <= set(args)
        notes = '本版使用 4 GiB 内存，首轮启用 CPU0 和 CPU1。\n'
        if dual_irq_fix:
            notes += '双核驱动已调整跨核唤醒和定时器中断处理。进入桌面后可同时测试底边上滑返回主屏幕。\n'
    notes += '''更新复用现有的 16 GiB Data 和已安装应用。
进入桌面后，连续滑动设置列表，再返回主屏幕，观察壁纸。记下是否出现桌面重载或黑壁纸，然后进入 recovery 运行 READ-IOS27-LOG.cmd。
日志里的 [myron compute] 会记录内核识别的内存、CPU1 启动状态，以及两个核心各自的定时器和核间中断计数。
'''
else:
    notes = '''本版保留已有 Metal GPU、CPU 帧缓冲显示和 UFS 持久日志。
停用 46087333358 新增的系统服务缓存覆盖，恢复读取原封存系统缓存；开机恢复仍需真机验证。
保留现有 Data 和 16 GiB 底层设备选择，不回退旧 Data；这不代表 APFS 已扩容。
扩容任务尚未证实执行，应用、黑壁纸与卡顿仍待修复；不要把此包当作扩容完成版。
'''
guide='myron iOS27 连续启动版\n\n' + notes + '''复用已安装的 unixnu，只更新原备份对应槽位的 boot。

将本包解压到原测试目录，START-IOS27-CONTINUOUS.cmd 与原 package、state 同层。
保留原 Android boot 备份、deployment.json、root-install.json 和全部原状态。
打开 START-IOS27-CONTINUOUS.cmd：
1 校验文件、原备份和安装记录。
2 手机进入 bootloader fastboot 后更新 boot；完整输入 START IOS。
正常启动自动进入 iOS，黑底苹果标志应保持到系统提交首帧。
若一直停在苹果标志，直接进入已有 recovery 采集启动日志。
保持手机处于 recovery，用 USB 连接电脑，运行 READ-IOS27-LOG.cmd。
需 recovery 的 root ADB；Android 本身不需要 root，使用系统 PATH 中的 adb/Python 3.11+。
发回程序显示的 myron-logs-日期时间.zip；即使提示解码失败，也请发回原始采集包。
采集前不要再次启动 iOS，以免下一次启动覆盖日志。不要重新安装或格式化 unixnu。
需要回 Android 时进入 bootloader fastboot，选 3，输入 RESTORE ANDROID。
恢复功能使用原 Android boot 备份，不依赖新镜像能否启动。

任何校验失败均保留错误日志，不修改 state 绕过检查。
本包不重分区、不切槽，不创建替代 Android 备份。
'''
text_trace = 'myron-boot-trace=1' in handoff['kernel_args'].split()
if dual_trace:
    order = '第一项双核，第二项单核' if dual_irq_fix else '第一项单核，第二项双核'
    guide=guide.replace('正常启动自动进入 iOS，黑底苹果标志应保持到系统提交首帧。',
        f'菜单倒数 5 秒启动第一项。{order}，第三项为显示启动阶段的双核。'
        '短按并松开音量加切换选项，按住约 1 秒再松开确认。')
    guide=guide.replace('若一直停在苹果标志，直接进入已有 recovery 采集启动日志。',
        '若第一项停在苹果标志，先进入 recovery 运行 READ-IOS27-LOG.cmd，保留这一份压缩包。'
        '之后可单独选第三项作对照，并标明每份日志对应的菜单项。')
    if r.get('menu_dispatch_stages'):
        guide = guide.replace('若第一项停在苹果标志，先进入 recovery 运行 READ-IOS27-LOG.cmd，保留这一份压缩包。',
            '选中第一项后，菜单下方会依次显示 M1（已选中）、M2（设备树）、M3（读取 initrd）、M4（调用 DarwinBoot）。'
            '若停住，请先拍下整个画面，保留末行的阶段或 EFI 错误，再进 recovery 运行 READ-IOS27-LOG.cmd。'
            '日志文件名表示读取时间，若启动编号和轮次与上次相同，则仍是上一次的记录。')
    if r.get('graphical_stage_caption'):
        guide = guide.replace('若停住，请先拍下整个画面，保留末行的阶段或 EFI 错误，再进 recovery 运行 READ-IOS27-LOG.cmd。',
            '苹果标志上方的 XNU: 一行显示内核最近到达的阶段，系统接管显示后该行消失。'
            '若停在苹果标志，记下最后一行；若只有标志，也请标明。')
        code = code.replace('If the Apple logo persists, collect the existing recovery log before booting iOS again.',
            'If the Apple logo persists, note the XNU stage above it, or report a logo with no stage text.')
elif r.get('cpu_control_menu', text_trace):
    menu_note = '菜单倒数 5 秒后自动用 4 GiB 双核启动。'
    if not text_trace:
        menu_note += '启动时显示苹果标志，随后由系统接管屏幕。'
    guide=guide.replace('正常启动自动进入 iOS，黑底苹果标志应保持到系统提交首帧。', menu_note +
        '第二项为相同镜像、相同 Data 的 4 GiB 单核对照。'
        '要选第二项，倒数时短按并松开音量加切换，再按住音量加约 1 秒后松开确认。')
if text_trace:
    guide=guide.replace('若一直停在苹果标志，直接进入已有 recovery 采集启动日志。',
        '若停住，先拍下整个屏幕的阶段码、RAM 字样或内核末行，再进 recovery 采集日志。'
        '双核停住时可重新启动同一镜像选单核，分别注明两次最后画面。')
    code=code.replace('If the Apple logo persists, collect the existing recovery log before booting iOS again.',
        'On a stall, photograph the on-screen stage before entering recovery to collect the log.')
if 'boot-progress=3' not in r['root_handoff']['kernel_args'].split():
    guide=guide.replace('正常启动自动进入 iOS，黑底苹果标志应保持到系统提交首帧。','此历史版本需在 UniXNU 菜单选择第一项。')
    guide=guide.replace('若一直停在苹果标志，','若启动停住，')
    code=code.replace('If the Apple logo persists,','If startup stalls,')
with tempfile.TemporaryDirectory() as temp:
    d=Path(temp)
    for name in ('myron_device_test.py','device_layout.py','prepare_root_bundle.py','test_boot_update.py','test_companion.py'):
        shutil.copyfile(source/name,d/name)
    (d/'myron_boot_update.py').write_text(code)
    # Execute the packaged helper itself with fake devices before exporting it.
    subprocess.run([sys.executable,str(d/'test_boot_update.py')],cwd=d,check=True)
    spec=importlib.util.spec_from_file_location('continuous_update',d/'myron_boot_update.py')
    u=importlib.util.module_from_spec(spec);spec.loader.exec_module(u);u.verify_release(a.candidate)
    a.output.parent.mkdir(parents=True,exist_ok=True)
    with zipfile.ZipFile(a.output,'w',compression=zipfile.ZIP_DEFLATED) as z:
        z.writestr('LICENSE-GopFramebuffer.txt',display_license['content'].encode())
        for name,path in [('AppleKeyStoreState','device/myron27/display/AppleKeyStoreState/LICENSE'),('ProcessTrace','device/myron27/package/LICENSE-ProcessTrace.txt')]:
            license_entry=display_delta['files'][path]
            assert sha(license_entry['content'].encode())==license_entry['sha256']
            z.writestr('LICENSE-'+name+'.txt',license_entry['content'].encode())
        for name,text in [('START-IOS27-CONTINUOUS.cmd',menu),('START-IOS27-CONTINUOUS-README-CN.txt',guide),('READ-IOS27-LOG.cmd',log_menu)]:
            z.writestr(name,text.replace('\r\n','\n').replace('\n','\r\n').encode())
        z.writestr(folder+'/myron_boot_update.py',code)
        for name in ('myron_device_test.py','device_layout.py','prepare_root_bundle.py'):z.write(d/name,folder+'/'+name)
        for name in ('deployment.json','root-startup.img','continuous-report.json'):z.write(a.candidate/name,folder+'/'+name)
        for name in (*log_files,'deployment.json','persistent-log.json'):z.write(a.candidate/name,log_folder+'/'+name)
    with zipfile.ZipFile(a.output) as z:
        assert z.testzip() is None;z.extractall(d/'readback')
    u.verify_release(d/'readback'/folder)
    assert (d/'readback'/log_folder/'deployment.json').read_bytes()==mraw
    for name in log_files:assert sha((d/'readback'/log_folder/name).read_bytes())==log_report['files'][name]
    assert (d/'readback'/'READ-IOS27-LOG.cmd').is_file()
result=dict(file=a.output.name,bytes=a.output.stat().st_size,sha256=sha(a.output.read_bytes()),run=a.run,
            native_producer=r['producer'],source_commit=m['continuous_boot']['source_commit'],
            boot_sha256=sha(image),kernel_sha256=r['kernel_sha256'],
            persistent_log=log_report,phone_tested=False,desktop_reached=False)
a.output.with_suffix('.json').write_text(json.dumps(result,indent=2)+'\n')
print(json.dumps(result,indent=2))
