// SPDX-License-Identifier: MIT
// Private to the Myron WCN7860 host translation unit. A GR1 read has caused
// an external abort on this board. Only use an idle stage-1 context provisioned
// by the platform. Never change CBAR/CBA2R or borrow UFS/display translations.
// Its table format is *not* inferred from SCTLR.M = 0. Check real translations
// before installing the stream match, with PCI bus mastering still disabled.
#pragma once

static int myron_wlan_wait_cb(size_t offset)
{
    for (unsigned poll = 0; poll < 10000; ++poll) {
        uint32_t value;
        WIFI_TRY(wifi_rd(W_SMMU, offset, &value));
        if (!(value & 1u)) return 0;
    }
    return ETIMEDOUT;
}

static int myron_wlan_verify_page(size_t cb, uint64_t iova, uint64_t expected)
{
    uint64_t par = 0;
    WIFI_TRY(myron_wlan_wait_cb(cb + 0x8f0));
    WIFI_TRY(wifi_access(W_SMMU, cb + 0x800, &iova, 1, 1));
    WIFI_TRY(myron_wlan_wait_cb(cb + 0x8f0));
    WIFI_TRY(wifi_access(W_SMMU, cb + 0x50, &par, 0, 1));
    // A deliberately absent page must fault. A mapped one must have exactly
    // the expected page frame, including physical address bits above 32.
    if (!expected) return (par & 1u) ? 0 : EACCES;
    return !(par & 1u) && (par & 0x0000fffffffff000ULL) == expected ? 0 : EFAULT;
}

static int myron_wlan_bind(size_t cb, const ArmSmmu4KStream *route)
{
    ArmSmmu4KContextImage image;
    if (!myron_wlan_claimed || !route || route->sid != MYRON_WLAN_SID ||
        route->slot != wifi_slot || cb != MYRON_WLAN_CB_BASE + wifi_bank * 4096u ||
        (wifi_context.id0 & (1u << 26)) || wifi_context.asid != 0xfe ||
        ArmSmmu4KEncodeContext(&wifi_context, &image) != ArmSmmu4KSuccess) return ENOTSUP;
    WIFI_TRY(myron_wlan_recheck());
    // Arm SMMUv2. Do not enable the context if any translation-control value
    // is not supported by this particular bank.
    const unsigned reg[] = {0x10, 0x30, 0x38, 0x3c};
    const uint32_t want[] = {image.tcr2, image.tcr, image.mair0, image.mair1};
    for (unsigned i = 0; i < 4; ++i) {
        uint32_t observed;
        WIFI_TRY(wifi_wr(W_SMMU, cb + reg[i], want[i]));
        WIFI_TRY(wifi_rd(W_SMMU, cb + reg[i], &observed));
        uint32_t extra = !i ? (observed & 0x60u & ~want[i]) : 0;
        if ((observed ^ want[i]) != extra) return ENOTSUP;
    }
    uint64_t roots[] = {image.ttbr0, image.ttbr1};
    for (unsigned i = 0; i < 2; ++i) {
        uint64_t observed = 0;
        WIFI_TRY(wifi_access(W_SMMU, cb + 0x20 + i * 8, &roots[i], 1, 1));
        WIFI_TRY(wifi_access(W_SMMU, cb + 0x20 + i * 8, &observed, 0, 1));
        if (observed != roots[i]) return ENOTSUP;
    }
    WIFI_TRY(wifi_wr(W_SMMU, cb + 0x610, wifi_context.asid));
    WIFI_TRY(wifi_wr(W_SMMU, cb + 0x7f0, 0xffffffffu));
    WIFI_TRY(myron_wlan_wait_cb(cb + 0x7f4));
    uint32_t ctl, fsr, cmd;
    const uint32_t requested = image.sctlr & ~(1u << 6); // no fault IRQ
    WIFI_TRY(wifi_wr(W_SMMU, cb, requested));
    WIFI_TRY(wifi_rd(W_SMMU, cb, &ctl));
    if ((ctl ^ requested) & ~0x1000u) return ENOTSUP;
    WIFI_TRY(myron_wlan_verify_page(cb, WIFI_IOVA, wifi_arena_first));
    WIFI_TRY(myron_wlan_verify_page(cb, WIFI_IOVA - 4096, 0));
    WIFI_TRY(myron_wlan_verify_page(cb, WIFI_IOVA + WIFI_DMA_BYTES - 4096,
                                  wifi_arena_last));
    WIFI_TRY(myron_wlan_verify_page(cb, WIFI_DMA_LIMIT, 0));
    WIFI_TRY(myron_wlan_verify_page(cb, WIFI_IOVA + WIFI_MSI_OFFSET,
                                  wifi_arena_msi));
    WIFI_TRY(wifi_rd(W_SMMU, cb + 0x58, &fsr));
    WIFI_TRY(wifi_rd(W_CFG, 4, &cmd));
    if ((fsr & 0xc00001feu) || (cmd & 6) != 2) return EIO;
    if (ArmSmmu4KCheckFaultedStreams(&wifi_smmu_io, route, 1, wifi_bank,
                                    &wifi_stream_result) != ArmSmmu4KSuccess) return EBUSY;

    // Publish the exact stream match with the route still faulting. From
    // this point keep the domain and backing pages even on an I/O error.
    const size_t smr = 0x800 + 4 * wifi_slot, s2cr = 0xc00 + 4 * wifi_slot;
    uint32_t readback;
    WIFI_TRY(wifi_rd(W_SMMU, smr, &readback));
    if (readback) return EBUSY;
    WIFI_TRY(wifi_wr(W_SMMU, smr, 0x80000000u | MYRON_WLAN_SID));
    WIFI_TRY(wifi_rd(W_SMMU, smr, &readback));
    if (readback != (0x80000000u | MYRON_WLAN_SID)) return EIO;
    WIFI_TRY(wifi_rd(W_SMMU, s2cr, &readback));
    if (readback != MYRON_WLAN_FAULT) return EBUSY;
    WIFI_TRY(wifi_wr(W_SMMU, s2cr, wifi_bank));
    WIFI_TRY(wifi_rd(W_SMMU, s2cr, &readback));
    if (readback != wifi_bank) return EIO;
    wifi_context_control = ctl;
    wifi_context_offset = cb;
    return 0;
}
