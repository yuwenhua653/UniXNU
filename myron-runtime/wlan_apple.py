# SPDX-License-Identifier: GPL-2.0-only
"""Adapt the pinned SM8850 Peach BSD endpoint to iOS 27 (24A446).

Upstream sources stay in the build tree. Add myron-wifi-event.patch to the
XNU patch series. The board must supply peach_wlan_publish after real attach.
"""
from pathlib import Path
import hashlib
import subprocess

HERE = Path(__file__).resolve().parent
BLOBS = {
    'PeachNet.h': '07edd658142ef425c0723521a6870296abe39cbd',
    'PeachNet.c': '0b9f9a52ef5f94ac6f76de38aa16d7e88d6ee661',
    'PeachApple80211.c': 'd43b8d6545ce945223aa6d59e76e9c72f74c85b0',
}


def once(text, old, new):
    if text.count(old) != 1:
        raise ValueError('Unexpected Peach source near ' + old[:44])
    return text.replace(old, new)


def between(text, start, stop, replacement=''):
    pos = text.index(start)
    return text[:pos] + replacement + text[text.index(stop, pos + len(start)):]


def _header(src):
    src = once(src, 'void peach_net_selection(', 'int peach_net_selection(')
    src = once(src, '    unsigned action;', '    unsigned action, assoc_bytes;')
    return once(src, 'int peach_net_init(void);', '''int peach_net_init(void);
int myron_net_power(unsigned);
void myron_apple_join_result(const uint8_t *, uint32_t);''')


def _apple(src):
    src = between(src, '/* iOS 16', '#include "PeachApple80211.h"',
                  '// Myron. Apple80211 association layouts 592 and 656 (24A446).\n#include "MyronWlanAssoc.h"\n')
    src = once(src, 'extern void pudding_fbcon_mark(const char *);', '')
    src = between(src, 'static unsigned apple_soft_power', 'static void erase')
    src = once(src, 'UniXNU Pudding WCN7860 Peach v2', 'Myron WCN7860 Peach v2')
    src = between(src, '    lck_mtx_lock(&apple_lock);', '    switch (r->type)',
                  '    unsigned powered = info.powered;\n')
    src = once(src, 'const uint8_t capabilities[13]', 'const uint8_t capabilities[12]')
    src = once(src, 'r->length && r->length < sizeof(capabilities)', 'r->length < sizeof(capabilities)')
    src = once(src, 'r->length = (uint32_t)want;', 'r->length = sizeof(capabilities);')
    src = once(src, 'r->length && r->length < sizeof(cc)', 'r->length < sizeof(cc)')
    # wifid supplies an output buffer. Never interpret its old contents as
    # a cap on the returned information elements, including the RSN element.
    src = between(src, '    unsigned room = sizeof(out->ies);', '    out->version = 1;', '''    const size_t head = offsetof(AppleScanResult, ies);
    if (r->length < head || !r->data || b->ssid_bytes > sizeof(out->ssid) ||
        b->ie_bytes > sizeof(b->ies)) {
        kfree_data(out, sizeof(*out)); return EINVAL;
    }
    size_t room = r->length - head;
    if (room > sizeof(out->ies)) room = sizeof(out->ies);
''')
    src = once(src, '    err = give(r, out, sizeof(*out));', '    int err = give_trunc(r, out, sizeof(*out));')
    src = once(src, 'int err = give(r, out, bytes);', 'int err = give_trunc(r, out, bytes);')
    src = once(src, '        int err = peach_net_bss(index, &b);',
               '        int err = peach_net_bss(index, &b);\n        if (err == EIO) result_next = 0;')
    auth = '''    case 2: {
        if (r->length < 12) return EINVAL;
        uint32_t auth[4] = {1, 1, info.security == PeachStationWpa2Psk ? 0x10u : 0, 0};
        return give_trunc(r, auth, sizeof(auth));
    }
'''
    src = between(src, '    case 2: {', '    case 103:')
    src = once(src, '    case 21: return give_val(r, info.result);', auth + '    case 21: return give_val(r, info.result);')
    src = between(src, 'static int join(', '    union { AppleJoin', '''static int join(const AppleRequest *r)
{
    if (!myron_assoc_supported(r->length, 1) || !r->data) return EINVAL;
''')
    src = between(src, '    {\n        char line[160];', '    if (version != 1')
    src = once(src, '    request.action = PeachControlJoin;', '    request.assoc_bytes = r->length;\n    request.action = PeachControlJoin;')
    src = between(src, '        lck_mtx_lock(&apple_lock);\n        unsigned soft_on', '        if (r->type == 10 &&')
    src = between(src, '        PeachNetInfo info; peach_net_info(&info);\n        if (info.state == PeachNetFailed', '    if (r->type == 90', '''        if (power[0] != 1 || power[1] != 1 || power[2] > 1) return EINVAL;
        err = myron_net_power(power[2]);
        if (err) return err;
        if (!power[2]) {
            lck_mtx_lock(&apple_lock);
            result_next = 0; ++result_generation;
            lck_mtx_unlock(&apple_lock);
        }
        peach_apple80211_event(1u);
        return 0;
    }
''')
    src = between(src, '    uint32_t in_len =', '    int err;')
    src = between(src, '    int t = r->type;', '    return err;\n}\nstatic void post',
                  '    myron_wlan_ioctl(command == APPLE_SET, r->type, err);\n')
    src = once(src, '    (void)kev_post_msg(&message);',
               '    if (kev_post_msg(&message)) myron_wlan_event_error();')
    src = once(src, 'void peach_apple80211_event(unsigned code)\n{', '''void myron_apple_join_result(const uint8_t *body, uint32_t bytes)
{
    post(PeachAppleJoinDone, bytes ? body : NULL, bytes);
}
void peach_apple80211_event(unsigned code)
{''')
    return src


def _network(src):
    src = once(src, '#include <sys/kern_control.h>', '#include <kern/clock.h>')
    # No auxiliary control socket on iOS. All requests use privileged
    # Apple80211 setters. No endpoint addresses, frame or port traces.
    src = once(src, 'static kern_ctl_ref net_control;', '')
    src = once(src, 'static unsigned net_trace[2], net_seen[2];', '')
    src = between(src, 'static errno_t control_connect(', 'int peach_net_request(', '#include "MyronWlanQueue.h"\n')
    src = between(src, '    lck_mtx_lock(&net_lock);\n    unsigned finishing_leave', 'void peach_net_status(', '''    return myron_enqueue(request);
}
int peach_net_init(void)
{
    if (net_snapshot.version) return EALREADY;
    net_snapshot.version = PEACH_CONTROL_VERSION;
    return 0;
}
''')
    src = between(src, '    /* A new manual join', '    unsigned scan_done', '''    struct myron_completion event = {0};
    state = myron_resolve(w, state, error, &event);
''')
    src = between(src, '    unsigned join_done =', '    net_snapshot.state = state;')
    src = between(src, '    if (join_done) {', '    if (w) {')
    src = once(src, '        net_channel_count = w->channel_count;', '''        net_channel_count = w->channel_count <= PEACH_WMI_SCAN_CHANNELS ? w->channel_count : 0;''')
    src = once(src, '        net_info_data.country = w->regulatory[w->radio.phy].alpha2;',
               '''        net_info_data.country = w->radio.phy < sizeof(w->regulatory)/sizeof(w->regulatory[0])
            ? w->regulatory[w->radio.phy].alpha2 : 0;''')
    src = once(src, '    if (w && w->scan_finished && !w->scan_active) {', '''    if (state == PeachNetFailed || state == PeachNetRecovering)
        net_info_data.powered = 0;
    if (state == PeachNetReady || state == PeachNetFailed || state == PeachNetRecovering) {
        net_info_data.security = 0;
        memset(&net_info_data.current, 0, sizeof(net_info_data.current));
    }
    if (w && myron_radio && state != PeachNetFailed && state != PeachNetRecovering &&
        w->scan_finished && !w->scan_active) {''')
    src = once(src, '        net_snapshot.count = w->scan_done ? w->bss_count : 0;', '''        net_snapshot.count = w->scan_done && w->bss_count <= PEACH_CONTROL_BSS &&
            w->bss_count <= PEACH_WMI_BSS_ENTRIES ? w->bss_count : 0;''')
    src = once(src, '            net_bss[i] = *b;', '''            if (b->ssid_bytes > sizeof(d->ssid) || b->ie_bytes > sizeof(b->ies)) {
                net_snapshot.count = 0; break;
            }
            net_bss[i] = *b;''')
    src = once(src, '    if (join_done) peach_apple80211_event(PeachAppleJoinDone);', '    myron_post(&event);')
    src = between(src, 'void peach_net_selection(', 'void peach_net_info(')
    src = once(src, '    out->state = net_snapshot.state;', '''    out->powered = myron_radio && net_info_data.powered;
    out->state = net_snapshot.state;''')
    src = once(src, '    if (!err) err = !net_online ||', '    if (!err) err = !myron_radio || net_leave_pending || net_snapshot.state != PeachNetOnline || !net_online ||')
    src = once(src, '    if (!mac || net_interface) return EINVAL;', '''    if (!mac || (mac[0] & 1u) || !memcmp(mac, "\\0\\0\\0\\0\\0\\0", 6) || net_interface ||
        !net_info_data.powered || net_snapshot.state != PeachNetReady) return EINVAL;''')
    src = once(src, '    err = ifnet_attach(p, NULL);', '''    /* XNU records the permanent link address only during attach. Give it
     * the global address confirmed by WMI before KEV_DL_IF_ATTACHED.
     * A local address can be per-boot. Keep it as the current address. */
    const int local = (mac[0] & 2u) != 0;
    struct sockaddr_dl address = {0};
    address.sdl_len = sizeof(address); address.sdl_family = AF_LINK;
    address.sdl_type = IFT_ETHER; address.sdl_alen = 6;
    memcpy(address.sdl_data, mac, 6);
    err = ifnet_attach(p, local ? NULL : &address);''')
    src = between(src, '    net_interface = p; /* retain', '    lck_mtx_lock(&net_lock);\n    snprintf(net_snapshot.interface_name', '''    if (local) err = ifnet_set_lladdr(p, mac, 6);
    if (!err) err = bpf_attach(p, DLT_EN10MB, 14, NULL, NULL);
    if (!err) err = ifnet_set_flags(p, IFF_UP, IFF_UP | IFF_RUNNING);
    if (err) { (void)ifnet_detach(p); ifnet_release(p); return err; }
    net_interface = p;
''')
    src = once(src, '    return peach_wlan_publish(net_snapshot.interface_name, mac);', '''    err = peach_wlan_publish(net_snapshot.interface_name, mac);
    if (err) { net_interface = NULL; (void)ifnet_detach(p); ifnet_release(p); }
    return err;''')
    src = once(src, '    unsigned changed = net_online', '''    if (up && (!myron_radio || net_leave_pending || net_snapshot.state != PeachNetOnline)) up = 0;
    unsigned changed = net_online''')
    src = between(src, '/* Bounded metadata only:', 'int peach_net_transmit(')
    src = once(src, 'if (!net_interface || !tx || !tx->authorized)', 'if (!tx || !tx->authorized || !myron_permit_data())')
    src = once(src, '        if (!err) trace_frame(0, net_frame, bytes);\n', '')
    src = once(src, '    trace_frame(1, packet, bytes);', '    if (!packet || !myron_permit_data()) return;')
    # Power and rejoin requests run on ioctl threads. A check at batch entry
    # does not cover the remaining frames or cancellation during an mbuf copy.
    # Keep the lock out of firmware, BPF and ifnet callbacks. The worker's
    # normal link teardown drains the pending packet and the rest of the queue.
    tx = '        err = peach_tx_send(tx, net_frame, bytes, 0);'
    src = once(src, tx, '        if (!myron_permit_data()) return 0;\n' + tx)
    rx = '    bpf_tap_in(net_interface, DLT_EN10MB, m, header, 14);'
    src = once(src, rx, '    if (!myron_permit_data()) { mbuf_freem(m); return; }\n' + rx)
    return src


def stage_peach(peach_dir):
    d = Path(peach_dir)
    files = {}
    for name, transform in (('PeachNet.h', _header), ('PeachNet.c', _network), ('PeachApple80211.c', _apple)):
        raw = (d / name).read_bytes().replace(b'\r\n', b'\n')
        if hashlib.sha1(b'blob %d\0' % len(raw) + raw).hexdigest() != BLOBS[name]:
            raise ValueError('Expected Pudding 7c04be09 ' + name)
        files[name] = transform(raw.decode()).encode()
    for name in ('MyronWlanAssoc.h', 'MyronWlanQueue.h'):
        files[name] = (HERE / name).read_bytes()
    for name, data in files.items():
        (d / name).write_bytes(data)


def stage(peach_dir, xnu_root):
    patch = HERE / 'myron-wifi-event.patch'
    cmd = ['git', 'apply', str(patch)]
    subprocess.run(cmd + ['--check'], cwd=xnu_root, check=True)
    stage_peach(peach_dir)
    subprocess.run(cmd, cwd=xnu_root, check=True)
