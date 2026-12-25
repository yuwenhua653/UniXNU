# SPDX-License-Identifier: GPL-2.0-only
"""Keep the Peach protocol objects out of the retained kernel's static data.

The board's single worker calls myron_wlan_state_init() after the local
firmware preflight, before peach_net_init() and before touching the radio.
Allocation failure must leave the worker before its hardware cleanup path.
"""

_MAIN = '''/* Myron wired WLAN state */
extern void *myron_wlan_zalloc(size_t bytes);
int myron_wlan_state_init(void);
PeachWmiBss (*myron_wlan_bss(void))[PEACH_WMI_BSS_ENTRIES];

// Protocol state and the BSD scan snapshot are distinct. The latter remains
// owned by the network lock while a firmware restart resets WMI and WLFW.
struct myron_wlan_storage {
    PeachWlfw wlfw;
    PeachWmi wmi;
    PeachWmiBss snapshot[PEACH_WMI_BSS_ENTRIES];
};
static struct myron_wlan_storage *myron_storage;
static unsigned myron_storage_busy;

int myron_wlan_state_init(void)
{
    // No partial allocation, no replacement of a live connection. Retain
    // the single allocation while network callbacks can still see it.
    if (__atomic_exchange_n(&myron_storage_busy, 1u, __ATOMIC_ACQ_REL))
        return EALREADY;
    struct myron_wlan_storage *state = myron_wlan_zalloc(sizeof(*state));
    if (!state) {
        __atomic_store_n(&myron_storage_busy, 0u, __ATOMIC_RELEASE);
        return ENOMEM;
    }
    __atomic_store_n(&myron_storage, state, __ATOMIC_RELEASE);
    return 0;
}

PeachWmiBss (*myron_wlan_bss(void))[PEACH_WMI_BSS_ENTRIES]
{
    struct myron_wlan_storage *state = __atomic_load_n(&myron_storage, __ATOMIC_ACQUIRE);
    return state ? &state->snapshot : NULL;
}
// Preserve the lvalue types, including sizeof() in wifi_restart_mission.
#define wifi_wmi (myron_storage->wmi)
#define wifi_wlfw (myron_storage->wlfw)
/* End Myron wired WLAN state */'''

_NET = '''/* Myron scan storage */
extern PeachWmiBss (*myron_wlan_bss(void))[PEACH_WMI_BSS_ENTRIES];
#define net_bss (*myron_wlan_bss())
/* End Myron scan storage */'''


def _once(text, old, new):
    if text.count(old) != 1:
        raise ValueError('Unexpected Peach storage declaration: ' + old[:48])
    return text.replace(old, new)


def stage_state(main: str, net: str) -> tuple[str, str]:
    """Transform pinned host and network C, preserving the reboot-time lifetime."""
    for name in ('wifi_wlfw', 'wifi_wmi'):
        reset = f'memset(&{name}, 0, sizeof({name}));'
        if main.count(reset) != 1:
            raise ValueError('Unexpected firmware recovery for ' + name)
    main = _once(main, 'static PeachWlfw wifi_wlfw;', _MAIN)
    main = _once(main, 'static PeachWmi wifi_wmi;', '')
    net = _once(net, 'static PeachWmiBss net_bss[PEACH_WMI_BSS_ENTRIES];', _NET)
    start = 'int peach_net_init(void)\n{'
    net = _once(net, start, start + '\n    if (!myron_wlan_bss()) return ENOMEM;')
    return main, net
