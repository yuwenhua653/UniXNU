// SPDX-License-Identifier: MIT
// Host-only. Compile against the same pinned builder as the real board.
#include <assert.h>
#include <errno.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include "ArmSmmu4K.h"
#define WIFI_IOVA 0x20000000ull
#define WIFI_DMA_LIMIT 0x30000000ull
#define WIFI_DMA_BYTES 0x920000u
#define WIFI_TABLE_BYTES 0x90000u
#define WIFI_MSI_OFFSET 0x808000u
static ArmSmmu4KConfig wifi_table_config;
static ArmSmmu4KResult wifi_table_result;
static uint64_t table[WIFI_TABLE_BYTES / 8], wifi_tables_pa;
static uintptr_t wifi_tables, wifi_arena;
static unsigned scenario, live;
static void *myron_wlan_zalloc(size_t bytes)
{
    if (scenario == 4) return NULL;
    assert(!live++);
    return calloc(1, bytes);
}
static void myron_wlan_free(void *p, size_t bytes)
{
    assert(live-- == 1 && bytes == WIFI_DMA_BYTES / 4096 * sizeof(ArmSmmu4KRange));
    free(p);
}
static uintptr_t myron_wlan_dma(size_t bytes, uint64_t *pa)
{
    if (pa) {
        assert(bytes == WIFI_TABLE_BYTES);
        *pa = 0x200000000ULL;
        return scenario == 2 ? 0 : (uintptr_t)table;
    }
    assert(bytes == WIFI_DMA_BYTES);
    return scenario == 3 ? 0 : 0x4000000;
}
static uint64_t myron_wlan_page(uintptr_t va)
{
    size_t off = va - 0x4000000;
    assert(off < WIFI_DMA_BYTES && !(off & 4095));
    if (off == WIFI_MSI_OFFSET) {
        if (scenario == 5) return 0;
        if (scenario == 6) return 0x100000001ULL;
        if (scenario == 7) return wifi_tables_pa;
        if (scenario == 8) return 1ull << 40;
    }
    return 0x100000000ull + off * (scenario == 1 ? 3 : 1);
}
#include "MyronWlanArena.h"
static uint64_t translation(uint64_t va)
{
    size_t i = 0;
    for (unsigned l = wifi_table_result.start_level; l <= 3; ++l) {
        uint64_t pte = table[i + ((va >> (39 - 9*l)) & 511)];
        if (!(pte & 1)) return 0;
        uint64_t pa = pte & 0x0000fffffffff000ull;
        if (l == 3) return pa;
        assert(pa >= wifi_tables_pa && pa - wifi_tables_pa < WIFI_TABLE_BYTES);
        i = (size_t)(pa - wifi_tables_pa) / 8;
    }
    abort();
}
int main(void)
{
    for (scenario = 0; scenario <= 8; ++scenario) {
        int rc = myron_wlan_arena(40);
        assert(!live);
        if (scenario >= 2) { assert(rc); continue; }
        assert(!rc && wifi_table_result.leaf_pages == WIFI_DMA_BYTES / 4096);
        assert(!translation(WIFI_IOVA - 4096) && !translation(WIFI_IOVA + WIFI_DMA_BYTES));
        for (size_t off = 0; off < WIFI_DMA_BYTES; off += 4096)
            assert(translation(WIFI_IOVA + off) == myron_wlan_page(wifi_arena + off));
        assert(translation(WIFI_IOVA) == wifi_arena_first);
        assert(translation(WIFI_IOVA + WIFI_DMA_BYTES - 4096) == wifi_arena_last);
        assert(translation(WIFI_IOVA + WIFI_MSI_OFFSET) == wifi_arena_msi);
    }
    puts("PASS Myron WCN7860 arena, 2336 contiguous or scattered pages, MSI, guards and failures");
    return 0;
}
