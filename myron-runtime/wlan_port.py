# SPDX-License-Identifier: GPL-2.0-only
"""Bind the SM8850 Peach driver to Myron's kernel, UFS reader and board profile."""
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import shutil
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor

from wlan_apple import stage_peach, once, between
from wlan_board import fetch_header
from wlan_firmware import profile
from wlan_loader import apply as apply_loader
from wlan_state import stage_state
from wlan_limits import harden

HERE = Path(__file__).resolve().parent
PEACH = 'scripts/vendor/wcn7860/'
HOST = 'scripts/pudding_wifi.c'


def sources():
    spec = json.loads((HERE / 'wlan-build.json').read_bytes())
    repo, rev = spec['repository'], spec['revision']
    root = os.environ.get('MYRON_WLAN_SOURCE')

    def get(path):
        if path != HOST and not re.fullmatch(PEACH + r'(Peach[A-Za-z0-9]+\.[ch]|LICENSE\.[A-Za-z0-9.-]+|SOURCE\.txt)', path):
            raise ValueError('Unexpected driver input: ' + path)
        if root:
            f = Path(root) / path
            if f.is_symlink() or Path(root).resolve() not in f.resolve().parents:
                raise ValueError('Unsafe wireless source')
            data = f.read_bytes()
        else:
            url = f'https://raw.githubusercontent.com/{repo}/{rev}/{path}'
            for attempt in range(4):
                try:
                    with urllib.request.urlopen(url, timeout=30) as res:
                        data = res.read(256 * 1024)
                    break
                except OSError:
                    if attempt == 3:
                        raise
                    time.sleep(1 << attempt)
        if sha256(data).hexdigest() != spec['sha256'][path]:
            raise ValueError('Unexpected wireless source: ' + path)
        return path, data

    with ThreadPoolExecutor(max_workers=6) as pool:
        return dict(pool.map(get, spec['sha256']))


_MAC = '''/* A device address, or a fresh local unicast address kept across recovery.
 * Do not import MAC strings from a boot argument or another board. */
static void pw_get_mac(unsigned char out[6])
{
    static unsigned char addr[6];
    static int initialized;
    if (!initialized) {
        DTEntry chosen;
        const void *mac = NULL;
        unsigned bytes = 0;
        if (SecureDTLookupEntry(NULL, "/chosen", &chosen) == kSuccess &&
            SecureDTGetProperty(chosen, "mac-address-wifi0", &mac, &bytes) == kSuccess &&
            bytes == 6 && mac) memcpy(addr, mac, 6);
        if ((addr[0] & 1) || !(addr[0]|addr[1]|addr[2]|addr[3]|addr[4]|addr[5])) {
            read_random(addr, sizeof(addr));
            addr[0] = (addr[0] & 0xfc) | 2;
        }
        initialized = 1;
    }
    memcpy(out, addr, 6);
}

'''

_MAP = '''static int wifi_map(unsigned index)
{
    if (index >= W_NWIN) return EINVAL;
    struct wifi_window *w = &wifi_windows[index];
    if (!w->va) w->va = myron_wlan_map(w->pa, w->bytes);
    return w->va ? 0 : ENOMEM;
}

'''

_RETIRE = '''/* Only reuse a station after firmware acknowledged removal and
 * the old queues were retired. A bound protected peer needs a fresh mission.
 * Keep the original per-boot DMA limit and shared recovery budget. */
static int myron_retire_connection(void)
{
    wifi_net_state = PeachNetRecovering;
    peach_net_leave();
    peach_rsn_clear(&wifi_rsn);
    if (wifi_fault) return EIO;
    if (wifi_station.phase == PeachStationOpenAssociated &&
        wifi_station.security == PeachStationOpen &&
        !peach_station_recover_unkeyed(&wifi_station) &&
        !wifi_tx.bound && !wifi_tx.authorized && wifi_station.phase == PeachStationIdle) {
        wifi_net_state = PeachNetReady;
        return 0;
    }
    if (wifi_fault || !wifi_wlfw.calibration_done || !wifi_wlfw.calibration.bytes ||
        !wifi_wmi.ready) return EIO;
    if (wifi_recoveries >= WIFI_RECOVERIES) return EBUSY;
    unsigned char mac[6];
    memcpy(mac, wifi_wmi.mac, sizeof(mac));
    ++wifi_recoveries;
    int err = wifi_restart_mission(wifi_wlfw.calibration);
    if (err) return err;
    if (!wifi_wmi.ready || memcmp(mac, wifi_wmi.mac, sizeof(mac)) ||
        wifi_tx.bound || wifi_tx.authorized || wifi_station.phase != PeachStationIdle)
        return EIO;
    wifi_net_state = PeachNetReady;
    return 0;
}

'''


def host(text):
    text = harden(text)
    text = between(text, ' * Boot-arg:', '#include <sys/param.h>',
                   ' * Myron 24A446: myron-wlan=0 disables this worker. */\n')
    text = between(text, '#include <sys/fcntl.h>', '#include <kern/clock.h>')
    text = between(text, '#include <vm/vm_kern.h>', '#include "vendor/wcn7860/PeachMhiFirmware.h"',
                   '#include <mach/vm_param.h>\n#include "ArmSmmu4KStreams.h"\n#include "MyronWlanHost.h"\n')
    text = between(text, 'extern kern_return_t thread_terminate', '/* Direct MMIO helper',
                   '''extern kern_return_t thread_terminate(thread_t);
void myron_wlan_worker(void *, wait_result_t);
/* Preserve evaluation of recovery counters without emitting packet diagnostics. */
static inline void wifi_log(const char *format, ...) { (void)format; }
#ifdef printf
#undef printf
#endif
#define printf wifi_log

''')
    for i, name in enumerate(('wifi_smmu_mtx', 'wifi_rpmh_mtx')):
        for op in ('lock', 'unlock'):
            text = text.replace(f'lck_mtx_{op}(&{name})', f'myron_wlan_{op}({i})')
    for name in ('RSC', 'CMDDB'):
        text = once(text, f'ml_io_map_unmappable((vm_offset_t)PW_{name}_PA, PW_{name}_SIZE, VM_WIMG_IO)',
                    f'myron_wlan_map(PW_{name}_PA, PW_{name}_SIZE)')
    text = between(text, '/* ---- VFS firmware reader', 'enum { W_GCC', _MAC)
    text = text.replace('pandora_firmware_pread(', 'myron_wlan_pread(')
    text = between(text, '/* Use kernel_map', 'static int\nwifi_access', _MAP)
    text = once(text, 'static uint64_t wifi_arena_pa, wifi_tables_pa;', 'static uint64_t wifi_tables_pa;')
    text = between(text, 'static vm_offset_t wifi_contig', 'static int\nwifi_dma_locked',
                   '#include "MyronWlanArena.h"\n\n')
    text = between(text, '    wifi_arena = wifi_contig(', '    clean_dcache64(',
                   """    static const uint8_t widths[] = {32, 36, 40, 42, 44, 48};
    unsigned encoding = (id2 >> 4) & 15;
    if (encoding >= sizeof(widths)) return ENOTSUP;
    wifi_phase = 107;
    WIFI_TRY(myron_wlan_arena(widths[encoding]));
    wifi_phase = 108;
""")
    text = once(text, 'static vm_offset_t wifi_owned_dma[WIFI_DMA_ALLOCATIONS];\n', '')
    text = between(text, '    vm_offset_t va = 0;\n    if (kmem_alloc(', '    pandora_apps_smmu_lock();',
                   '''    vm_offset_t va = myron_wlan_dma(rounded, NULL);
    if (!va) return ENOMEM;
    wifi_allocations++;
''')
    text = once(text, 'ptoa_64(pmap_find_phys(kernel_pmap, va + off)) + ((va + off) & PAGE_MASK)',
                'myron_wlan_page(va + off)')
    text = text.replace('clean_dcache64(wifi_tables_pa, WIFI_TABLE_BYTES, TRUE);',
                        '__asm__ volatile("dsb sy" ::: "memory");')
    text = once(text, 'static ArmSmmu4KStreamState wifi_stream;\n', '')
    text = once(text, 'static int\nwifi_dma_locked(void)',
                '#include "MyronWlanDomain.h"\n\nstatic int\nwifi_dma_locked(void)')
    text = between(text, '    /* No qcom,actlr entry', '    wifi_table_next =',
                   '    wifi_phase = 109;\n    WIFI_TRY(myron_wlan_bind(cbbase + wifi_bank * page, &route));\n')
    text = between(text, 'static int wifi_peer_metadata_diagnostic', 'static int wifi_packet_receive')
    text = text.replace('    WIFI_TRY(wifi_peer_metadata_diagnostic());\n', '')
    text = between(text, '    int capture = 0;', '    return err;\n}\nstatic const PeachCeOps', '    (void)message;\n')
    text = between(text, 'static int\nwifi_rddm_reason', 'static int\nwifi_boot_firmware')
    text = between(text, '    wifi_phase = 16;', 'static int wifi_start(void)', '    wifi_phase = 16;\n    return 0;\n}\n\n')
    text = between(text, '    uint64_t fw_bytes = 0;', '    WIFI_TRY(wifi_boot_firmware((PeachMhiDma){0}));',
                   '''    wifi_phase = 110;
    if (PAGE_SIZE != 4096) return ENOTSUP;
    for (unsigned i = 0; i < W_NWIN; i++) WIFI_TRY(wifi_map(i));
    WIFI_TRY(wifi_power());
    WIFI_TRY(wifi_pcie_resources());
    WIFI_TRY(wifi_pcie_link());
    WIFI_TRY(wifi_dma());
''')
    request = 'static int wifi_connection_request(void)'
    text = once(text, request, _RETIRE + request)
    text = between(text, '    if (wifi_request.action == PeachControlJoin)',
                   '    if (wifi_request.action == PeachControlLeave)', '''    if (wifi_tx.bound) {
        err = myron_retire_connection();
        if (err) {
            /* Never run the pre-key retry path on a half-reset device. */
            wifi_net_state = PeachNetFailed;
            goto clear_request;
        }
    }
''')
    text = once(text, '        peach_net_selection(&wifi_wmi.bss[selected], j->security);',
                '        if (!peach_net_selection(&wifi_wmi.bss[selected], j->security)) goto clear_request;')
    text = once(text, '        if (err) err = wifi_connection_recover(err);',
                '        if (err && wifi_net_state == PeachNetFailed) break;\n'
                '        if (err) err = wifi_connection_recover(err);')
    text = once(text, 'static void\nwifi_thread(', 'void\nmyron_wlan_worker(')
    text = once(text, '    wifi_sleep(NULL, 20000000);\n', '')
    text = once(text, '        wifi_mhi_failure();\n', '')
    text = text[:text.index('    if (wifi_boot_mode == 2')] + '''    peach_net_stop(err);
    peach_rsn_clear(&wifi_rsn);
    if ((wifi_phase >= 3 && wifi_phase <= 16) || (wifi_phase >= 107 && wifi_phase <= 109)) wifi_contain();
    myron_wlan_firmware_release();
    myron_wlan_progress(wifi_phase, err, PeachNetFailed, 0);
    thread_terminate(current_thread());
}
'''
    text = once(text, '        if (!err) wifi_sleep(NULL, wifi_tx.bound ?',
                '        if (!err) myron_wlan_progress(wifi_phase, 0, wifi_net_state, wifi_wmi.bss_count);\n'
                '        if (!err) wifi_sleep(NULL, wifi_tx.bound ?')
    text = once(text, '    if (!wifi_context_offset) wifi_phase = 106;',
                '    if (!wifi_context_offset) {\n        wifi_phase = 106;\n    }')
    for n in (*range(1, 17), *range(104, 111)):
        indent = '        ' if 104 <= n <= 106 else '    '
        text = once(text, f'{indent}wifi_phase = {n};',
                    f'{indent}wifi_phase = {n};\n{indent}myron_wlan_progress({n}, 0, wifi_net_state, 0);')
    for bad in ('kmem_alloc', 'pmap_', 'fbdump', 'pudding_', 'wifi_peer_metadata_diagnostic(',
                'PE_parse_boot_arg', 'lck_mtx_', 'wifi_boot_mode', 'wifi_mhi_failure', 'vn_open'):
        if bad in text.replace('pudding_gpu/usb/touch', ''):
            raise ValueError('Unexpected host dependency ' + bad)
    return text


def stage(wlan):
    raw = sources()
    p = wlan / 'vendor/wcn7860'
    # The handoff test reconstructs in place twice. Overwrite the generated
    # inputs with pinned bytes on each pass, without following stale links.
    for directory in (wlan, p.parent, p):
        if directory.is_symlink() or (directory.exists() and
                any(child.is_symlink() for child in directory.iterdir())):
            raise ValueError('Symlink in generated WLAN tree')
    p.mkdir(parents=True, exist_ok=True)
    for key, value in raw.items():
        if key != HOST:
            (p / Path(key).name).write_bytes(value)
    (p / 'NezhaPcieData.h').write_text(fetch_header(os.environ.get('MYRON_WLAN_DT_CACHE')))
    (p / 'PeachWlfw.c').write_bytes(profile(raw[PEACH + 'PeachWlfw.c']))
    stage_peach(p)
    network = p / 'PeachNet.c'
    main, net = stage_state(host(raw[HOST].decode()), network.read_text())
    network.write_text(net)
    (wlan / 'myron_wifi.c').write_text(main)
    for name in ('MyronWlanHost.cpp', 'MyronWlanHost.h', 'MyronWlanArena.h', 'MyronWlanDomain.h'):
        shutil.copyfile(HERE / name, wlan / name)
    # LCK_*_DECLARE relies on XNU startup sections. The root native objects
    # are initialized later. Use the same four runtime-allocated IO locks.
    for filename, ident, channel in (('PeachNet.c', 'net', 2), ('MyronWlanQueue.h', 'net', 2),
                                     ('PeachApple80211.c', 'apple', 3)):
        path = p / filename
        text = path.read_text()
        if filename.endswith('.c'):
            text, count = re.subn(r'^static LCK_GRP_DECLARE\([^\n]*\nstatic LCK_MTX_DECLARE\([^\n]*\n',
                                  '#include "MyronWlanHost.h"\n', text, flags=re.M)
            if count != 1:
                raise ValueError('Unexpected Wi-Fi locks: ' + filename)
        for op in ('lock', 'unlock'):
            text = text.replace(f'lck_mtx_{op}(&{ident}_lock)', f'myron_wlan_{op}({channel})')
        if 'lck_mtx_' in text or 'LCK_MTX_DECLARE' in text:
            raise ValueError('Static startup lock left in ' + filename)
        path.write_text(text)
    shutil.copyfile(HERE / 'wlan_build.py', wlan / 'wlan_build.py')


def stage_board(d, u, replace):
    stage(d / 'wlan')
    # Board identity is independent of runtime availability. A network device
    # is published only after discovery, calibration, WMI READY and BSD attach.
    board = '    compatible = "xiaomi,myron", "qcom,sm8850";'
    replace(d / 'dts/myron.dts', board, board + """
    wlan {
        compatible = "qcom,cnss-peach";
        unixnu,adt-name = "wlan";
        status = "okay";
    };""")
    boundary = "stage = a.out / 'stage'; dest = stage / 'EFI/UniXNU/Payloads'; dest.mkdir(parents=True)"
    replace(d / 'build_payload.py', boundary,
            """if parse(adt).get('/device-tree/arm-io/wlan', {}).get('compatible') != b'qcom,cnss-peach\\0':
    raise ValueError('Generated ADT lacks the Myron CNSS wireless device')
audit['wlan_compatible'] = 'qcom,cnss-peach'
""" + boundary)
    apply_loader(u, replace)
    replace(u / 'MyronUfsProbe.cpp', '#include "MyronWlanFirmware.h"',
            '#if MYRON_GPU_NATIVE && MYRON_ROOT_BOOT\n'
            '#define MYRON_RADIO_PRESENT 1\n#include "MyronWlanFirmware.h"\n'
            'extern "C" size_t myron_wlan_report(char *,size_t);\n#endif')
    replace(u / 'MyronBootLog.h', '  const size_t processRemaining=',
            '#if defined(MYRON_RADIO_PRESENT)\n'
            '  const size_t radioRemaining=MyLogSlotBlocks*MyLogBlock-(size_t)prefix;\n'
            '  prefix+=(int)myron_wlan_report((char *)slot+prefix,radioRemaining<192?radioRemaining:192);\n'
            '#endif\n  const size_t processRemaining=')
    replace(d / 'MyronStorageBoot.cpp', 'extern "C" void myron_gpu_start(void);',
            'extern "C" void myron_gpu_start(void);\nextern "C" void myron_wlan_start(void);')
    replace(d / 'MyronStorageBoot.cpp', '            myron_gpu_start();',
            '            myron_gpu_start();\n            myron_wlan_start();')
    patches = d / 'patches/xnu'
    with (patches / 'series').open('a') as out:
        for patch in ('myron-wifi-event.patch', 'myron-4k-constant-pad.patch'):
            shutil.copyfile(HERE / patch, patches / patch)
            out.write(patch + '\n')
    replace(d / 'gpu/gpu_build.py', '    return objects, keep, report', '''
    import sys
    sys.path.insert(0, str(here/'wlan'))
    from wlan_build import compile_wlan
    radio, entries, report['wlan'] = compile_wlan(tree, here/'wlan', out/'wlan', builder, target, env, record)
    return objects + radio, keep + entries, report''')
