# SPDX-License-Identifier: GPL-2.0-only
"""Board-specific bounds and ownership checks for the pinned Peach host."""

_DB = '''/* Myron command DB validation */
static int
pw_cmddb_find(const char *res, uint32_t *addr, uint32_t *aux, uint32_t *auxlen, unsigned *slave_out)
{
    uint32_t key[2] = {0, 0};
    unsigned n = 0, found = 0;
    uint32_t address = 0, offset = 0, bytes = 0;
    if (!res || !*res || !addr || !pw_db_va ||
        pw_rd32(pw_db_va, 4) != PW_CMDDB_MAGIC) return EINVAL;
    while (n < 8 && res[n]) {
        key[n / 4] |= (uint32_t)(uint8_t)res[n] << (8 * (n % 4));
        n++;
    }
    if (res[n]) return EINVAL;
    for (unsigned i = 0; i < 8; i++) {
        uint32_t h = 8 + 16 * i;
        unsigned slave = pw_db16(h);
        if (!slave) break;
        uint32_t entries = 144u + pw_db16(h + 2);
        uint32_t data = 144u + pw_db16(h + 4);
        unsigned count = pw_db16(h + 6);
        if ((entries & 3) || entries > PW_CMDDB_SIZE || data > PW_CMDDB_SIZE ||
            count > (PW_CMDDB_SIZE - entries) / 24u) return EINVAL;
        for (unsigned j = 0; j < count; j++) {
            uint32_t e = entries + 24u * j;
            if (pw_rd32(pw_db_va, e) != key[0] || pw_rd32(pw_db_va, e + 4) != key[1])
                continue;
            if (found) return EINVAL;
            address = pw_rd32(pw_db_va, e + 16);
            bytes = pw_db16(e + 20);
            offset = data + pw_db16(e + 22);
            if (!address || (address & 3) || ((address >> 16) & 7) != slave ||
                offset > PW_CMDDB_SIZE || bytes > PW_CMDDB_SIZE - offset) return EINVAL;
            found = slave;
        }
    }
    if (!found) return ENOENT;
    *addr = address;
    if (aux) *aux = offset;
    if (auxlen) *auxlen = bytes;
    if (slave_out) *slave_out = found;
    return 0;
}

static int myron_vrm(const char *name, uint32_t off, uint32_t *target)
{
    unsigned slave;
    uint32_t addr;
    int rc = pw_cmddb_find(name, &addr, NULL, NULL, &slave);
    if (rc) return rc;
    if (slave != 4 || (off != 0 && off != 4 && off != 8) ||
        (addr & 0xffffu) > 0xffffu - off) return EINVAL;
    *target = addr + off;
    return 0;
}

static int myron_arc(const char *name, uint32_t vlvl, uint32_t *target, uint32_t *level)
{
    uint32_t addr, aux, len, prev = 0;
    unsigned slave;
    int rc = pw_cmddb_find(name, &addr, &aux, &len, &slave);
    if (rc) return rc;
    if (slave != 3 || len < 2 || ((aux | len) & 1)) return EINVAL;
    for (uint32_t i = 0; i < len / 2; i++) {
        uint32_t v = pw_db16(aux + 2*i);
        if (i && !v) break;  /* trailing padding, not the zero-voltage state */
        if (v < prev) return EINVAL;
        if (v >= vlvl) {
            *target = addr;
            *level = i;
            return 0;
        }
        prev = v;
    }
    return ENOTSUP;
}
/* End Myron command DB validation */

'''


def _once(text, old, new):
    if text.count(old) != 1:
        raise ValueError('Unexpected Peach platform statement ' + old[:48])
    return text.replace(old, new)


def _span(text, begin, end, new):
    if text.count(begin) != 1:
        raise ValueError('Unexpected Peach platform block ' + begin[:48])
    start = text.index(begin)
    return text[:start] + new + text[text.index(end, start + len(begin)):]


def _power(text):
    text = _span(text, 'static int\npw_cmddb_find(', 'static int\npw_rpmh_write1_locked(', _DB)
    text = _once(text, 'magic != PW_CMDDB_MAGIC || major < 3u',
                 'magic != PW_CMDDB_MAGIC || id == 0xffffffffu || major < 3u')
    text = _span(text, '\tuint32_t addr = 0;\n\tunsigned slave = 0;', '\tlck_mtx_unlock(&wifi_rpmh_mtx);',
                 '''    uint32_t addr = 0;
    if (!err) err = myron_vrm(name, off, &addr);
    if (!err) err = pw_rpmh_write1_locked(addr, val);
''')
    text = _span(text, '\tuint32_t addr = 0, aux = 0, len = 0;', '\tlck_mtx_unlock(&wifi_rpmh_mtx);',
                 '''    uint32_t addr = 0, level = 0;
    if (!err) err = myron_arc(name, vlvl, &addr, &level);
    if (!err) err = pw_rpmh_write1_locked(addr, level);
''')
    return _once(text, '    wifi_step = "board power";', '''    if (!wifi_context_offset) {
        /* Reject conflicts and incomplete power tables before the first pin or vote. */
        uint32_t target, level;
        pandora_apps_smmu_lock();
        wifi_phase = 104;
        int err = myron_wlan_preflight();
        pandora_apps_smmu_unlock();
        if (err) return err;
        lck_mtx_lock(&wifi_rpmh_mtx);
        wifi_phase = 105;
        err = pw_rpmh_init_locked();
        for (unsigned i = 0; !err && i < sizeof(rails) / sizeof(rails[0]); ++i)
            err = myron_vrm(rails[i].name, rails[i].mode ? 8 : 4, &target);
        if (!err) err = myron_vrm("C1A_E0", 4, &target);
        if (!err) err = myron_arc("lmx.lvl", 384, &target, &level);
        lck_mtx_unlock(&wifi_rpmh_mtx);
        if (err) return err;
    }
    if (!wifi_context_offset) wifi_phase = 106;
    wifi_step = "board power";''')

_ACCESS = '''/* Myron apps SMMU access */
#define MYRON_WLAN_SID 0x1401u
#define MYRON_WLAN_CB_BASE 0x80000u
#define MYRON_WLAN_FAULT (2u << 16)
static uint32_t myron_wlan_route;
static unsigned myron_wlan_claimed;

static int myron_wlan_access_ok(size_t off, unsigned write, unsigned wide, uint64_t value)
{
    /* Myron GR1 faults at EL1. No probing CBAR/CBA2R, changing global
     * policy, clearing global faults, or walking other devices' banks. */
    if (off < 0x1000u) {
        if (wide) return 0;
        if (!write)
            return off == 0 || off == 8 || off == 0x20 || off == 0x24 ||
                   off == 0x28 || off == 0x48 || (off >= 0x800 && off < 0xa00) ||
                   (off >= 0xc00 && off < 0xe00);
        if (!myron_wlan_claimed || !wifi_slot || wifi_slot >= 128) return 0;
        if (off == 0x800 + wifi_slot * 4) return value == (0x80000000u | MYRON_WLAN_SID);
        return off == 0xc00 + wifi_slot * 4 && (value == MYRON_WLAN_FAULT || value == wifi_bank);
    }
    if (wifi_bank != 78 && wifi_bank != 79) return 0;
    return (off >> 12) == ((MYRON_WLAN_CB_BASE >> 12) + wifi_bank) &&
        (!write || myron_wlan_claimed);
}
/* End Myron apps SMMU access */

'''

_ROUTES = '''/* Myron isolated WLAN route */
static int myron_wlan_routes(unsigned *free_slot, uint32_t *initial, unsigned *occupied)
{
    uint32_t id0, id1, id2, cr0, cr2, gfsr;
    WIFI_TRY(wifi_rd(W_SMMU, 0x20, &id0));
    WIFI_TRY(wifi_rd(W_SMMU, 0x24, &id1));
    WIFI_TRY(wifi_rd(W_SMMU, 0x28, &id2));
    unsigned slots = id0 & 255, sidbits = (id0 >> 9) & 15;
    if (id0 & (1u << 26)) return ENOSYS; /* ATOSNS: translation verification unavailable */
    if (id1 != 0x60000051u || !slots || slots > 128 || sidbits < 13 ||
        !(id0 & (1u << 30)) || !(id0 & (1u << 27)) ||
        (id0 & (1u << 8)) || /* extended stream IDs */
        !(id2 & (1u << 12)) || ((id2 >> 4) & 15) > 5 || ((id2 >> 8) & 15) > 5 ||
        wifi_windows[W_SMMU].bytes != 0x100000u) return ENOTSUP;
    WIFI_TRY(wifi_rd(W_SMMU, 0, &cr0));
    WIFI_TRY(wifi_rd(W_SMMU, 8, &cr2));
    WIFI_TRY(wifi_rd(W_SMMU, 0x48, &gfsr));
    if ((cr0 & 0x40fu) != 0x406u || (cr2 & 0xa0000000u)) return ENOTSUP;
    if (gfsr) return EBUSY;

    unsigned chosen = 0, used = 0;
    uint32_t route = 0, sidmask = (1u << sidbits) - 1;
    for (unsigned s = 0; s < slots; ++s) {
        uint32_t smr, s2cr;
        WIFI_TRY(wifi_rd(W_SMMU, 0x800 + 4*s, &smr));
        WIFI_TRY(wifi_rd(W_SMMU, 0xc00 + 4*s, &s2cr));
        /* Reserve slot zero for the firmware UFS stream. Never repurpose
         * a masked, preassigned, bypass, or partially programmed entry. */
        if (!smr && s && (!s2cr || s2cr == MYRON_WLAN_FAULT)) {
            if (!chosen || s2cr == MYRON_WLAN_FAULT) {
                chosen = s;
                route = s2cr;
            }
            continue;
        }
        if ((smr & 0x80000000u) &&
            !((smr ^ MYRON_WLAN_SID) & ~(smr >> 16) & sidmask)) return EBUSY;
        unsigned type = (s2cr >> 16) & 3, bank = s2cr & 255;
        if (type == 3 || (!type && bank >= 81)) return EBUSY;
        if (bank == 78 || bank == 79) used |= 1u << (bank - 78);
    }
    if (!chosen || used == 3) return EBUSY;
    *free_slot = chosen;
    *initial = route;
    *occupied = used;
    return 0;
}

static int myron_wlan_idle(void)
{
    if (wifi_bank != 78 && wifi_bank != 79) return ENOTSUP;
    size_t cb = MYRON_WLAN_CB_BASE + wifi_bank * 4096u;
    uint32_t ctl, fsr, actlr;
    uint64_t ttbr0, ttbr1;
    WIFI_TRY(wifi_rd(W_SMMU, cb, &ctl));
    if (ctl) return EBUSY;
    WIFI_TRY(wifi_rd(W_SMMU, cb + 4, &actlr));
    WIFI_TRY(wifi_rd(W_SMMU, cb + 0x58, &fsr));
    if (actlr || (fsr & 0xc00001feu)) return EBUSY;
    WIFI_TRY(wifi_access(W_SMMU, cb + 0x20, &ttbr0, 0, 1));
    WIFI_TRY(wifi_access(W_SMMU, cb + 0x28, &ttbr1, 0, 1));
    return (ttbr0 || ttbr1) ? EBUSY : 0;
}

static int myron_wlan_preflight(void)
{
    unsigned used;
    if (myron_wlan_claimed) return EBUSY;
    wifi_bank = wifi_slot = 0;
    WIFI_TRY(myron_wlan_routes(&wifi_slot, &myron_wlan_route, &used));
    /* Only the two upper NS candidates. Leave CB80, all active routes,
     * and all low firmware, display and secure banks entirely alone. */
    for (unsigned b = 78; b <= 79; ++b) {
        if (used & (1u << (b - 78))) continue;
        wifi_bank = b;
        int rc = myron_wlan_idle();
        if (!rc) return 0;
        wifi_bank = 0;
        if (rc != EBUSY) return rc;
    }
    return EBUSY;
}

static int myron_wlan_recheck(void)
{
    unsigned slot, used;
    uint32_t initial, id, command;
    if (wifi_bank != 78 && wifi_bank != 79) return EBUSY;
    WIFI_TRY(wifi_rd(W_CFG, 0, &id));
    WIFI_TRY(wifi_rd(W_CFG, 4, &command));
    if (id != 0x110e17cbu || (command & 6) != 2) return EBUSY;
    WIFI_TRY(myron_wlan_routes(&slot, &initial, &used));
    if (wifi_slot != slot || initial != myron_wlan_route ||
        (used & (1u << (wifi_bank - 78)))) return EBUSY;
    return myron_wlan_idle();
}
/* End Myron isolated WLAN route */

'''

_SETUP = '''    WIFI_TRY(myron_wlan_recheck());
    if (myron_wlan_claimed) return EBUSY;
    const uint64_t page = 4096, cbbase = MYRON_WLAN_CB_BASE;
    const unsigned asid = 0xfe;  /* dedicated to WLAN, never borrowed from another bank */
    uint32_t id0, id1, id2;
    WIFI_TRY(wifi_rd(W_SMMU, 0x20, &id0));
    WIFI_TRY(wifi_rd(W_SMMU, 0x24, &id1));
    WIFI_TRY(wifi_rd(W_SMMU, 0x28, &id2));
    if (id1 != 0x60000051u) return ENOTSUP;
    wifi_smmu_io = (ArmSmmu4KIo){NULL, wifi_windows[W_SMMU].bytes,
        wifi_smmu_read32, wifi_smmu_read64, wifi_smmu_write32, wifi_smmu_write64, wifi_smmu_barrier};
    ArmSmmu4KStream route = {wifi_slot, MYRON_WLAN_SID};
'''

_CLAIM = '''    WIFI_TRY(myron_wlan_recheck());
    myron_wlan_claimed = 1;
    if (!myron_wlan_route) {
        WIFI_TRY(wifi_wr(W_SMMU, 0xc00 + wifi_slot * 4, MYRON_WLAN_FAULT));
        myron_wlan_route = MYRON_WLAN_FAULT;
    }
    if (ArmSmmu4KCheckFaultedStreams(&wifi_smmu_io, &route, 1, wifi_bank,
        &wifi_stream_result) != ArmSmmu4KSuccess) return EBUSY;
    WIFI_TRY(myron_wlan_recheck());
'''


def harden(main: str) -> str:
    """Apply before the kernel bindings and CB-only S1 setup."""
    main = _power(main)
    access = 'static int\nwifi_access(unsigned window,'
    # wlan_port replaces the mapping helper up to this signature.
    main = _once(main, 'static void\nwifi_sleep(', _ACCESS + 'static void\nwifi_sleep(')
    if main.count(access) != 1:
        raise ValueError('Unexpected Peach MMIO accessor')
    main = _once(main, '    struct wifi_window *w = &wifi_windows[window];', '''    if (window >= W_NWIN || !value) return EINVAL;
    if (window == W_SMMU && !myron_wlan_access_ok(off, write, wide, write ? *value : 0))
        return ENOTSUP;
    struct wifi_window *w = &wifi_windows[window];''')
    main = _once(main, 'if (!w->va || (off &', 'if (!w->va || w->bytes < bytes || (off &')
    main = _once(main, 'static int\nwifi_power(void)', _ROUTES + 'static int\nwifi_power(void)')
    dma = 'static int\nwifi_dma_locked(void)\n{\n'
    main = _span(main, dma, '    wifi_arena = wifi_contig(', dma + _SETUP)
    marker = '    /* No qcom,actlr entry'
    main = _once(main, marker, _CLAIM + marker)
    return main
