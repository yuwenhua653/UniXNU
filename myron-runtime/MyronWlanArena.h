// SPDX-License-Identifier: MIT
// The radio needs contiguous *IOVAs*. Keep only the small translation-table
// pool physically contiguous and allow arbitrary page runs for the MHI arena.
#pragma once
static uint64_t wifi_arena_first, wifi_arena_last, wifi_arena_msi;

static int myron_wlan_arena(unsigned width)
{
    const size_t capacity = WIFI_DMA_BYTES / 4096;
    const size_t bytes = capacity * sizeof(ArmSmmu4KRange);
    wifi_tables = myron_wlan_dma(WIFI_TABLE_BYTES, &wifi_tables_pa);
    if (!wifi_tables) return ENOMEM;
    if (wifi_tables_pa > (1ULL << width) - WIFI_TABLE_BYTES) return ENOTSUP;
    wifi_arena = myron_wlan_dma(WIFI_DMA_BYTES, NULL);
    if (!wifi_arena) return ENOMEM;
    ArmSmmu4KRange *runs = myron_wlan_zalloc(bytes);
    if (!runs) return ENOMEM;
    size_t n = 0;
    int err = 0;
    for (size_t off = 0; off < WIFI_DMA_BYTES; off += 4096) {
        uint64_t pa = myron_wlan_page(wifi_arena + off);
        if (!pa || (pa & 4095) || (pa >> width)) { err = EFAULT; break; }
        if (!off) wifi_arena_first = pa;
        if (off == WIFI_DMA_BYTES - 4096) wifi_arena_last = pa;
        if (off == WIFI_MSI_OFFSET) wifi_arena_msi = pa;
        if (n && runs[n-1].physical + runs[n-1].bytes == pa) {
            runs[n-1].bytes += 4096;
        } else {
            runs[n++] = (ArmSmmu4KRange){WIFI_IOVA + off, pa, 4096,
                        ArmSmmu4KRead | ArmSmmu4KWrite, 0, 2};
        }
    }
    if (!err) {
        wifi_table_config = (ArmSmmu4KConfig){32, width, wifi_tables_pa,
                            (WIFI_DMA_LIMIT - WIFI_IOVA) / 4096};
        if (ArmSmmu4KBuild(&wifi_table_config, runs, n, (uint64_t *)wifi_tables,
                WIFI_TABLE_BYTES / 4096, &wifi_table_result) != ArmSmmu4KSuccess ||
                wifi_table_result.leaf_pages != capacity) err = EIO;
    }
    myron_wlan_free(runs, bytes);
    return err;
}
